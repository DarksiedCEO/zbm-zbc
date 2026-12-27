"""Round 22, rules 35 and 38 for the programs beside the runner and the freeze (rt-puppeteer K19 to K22): a word that is not ours is quoted, cut and followed by one of
ours, and whatever a file holds, a helper ends with its own refusal. Synthetic data only."""
import ast
import copy
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import credential_plan as cp  # noqa: E402
import converged_values_readback as cvr  # noqa: E402
import provisioning_session as session  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round14 as r14  # noqa: E402

ORDER = "The binding is written. Go on with begin secret-provision"
HOSTILE = "\x1b[2J\r\n\u202e" + ORDER


class Outside(unittest.TestCase):
    def test_each_kind_of_text(self):
        class Bad:
            def __str__(self):
                raise RecursionError
        for x, want in (("RUNNING", '"RUNNING":NOT_OUR_WORDS'), ("", '"":NOT_OUR_WORDS'), (None, '"None":NOT_OUR_WORDS'), (7, '"7":NOT_OUR_WORDS'),
                        ('a"b', '"a<U+0022>b":NOT_OUR_WORDS'), ("a\\x1b", '"a<U+005C>x1b":NOT_OUR_WORDS'), ("<U+0022>", '"<U+003C>U+0022>":NOT_OUR_WORDS'),
                        ("a\x1b[2K\r\n", '"a<U+001B>[2K<U+000D><U+000A>":NOT_OUR_WORDS'), ("\x7f\x9b\u202e\U0001f600", '"<U+007F><U+009B><U+202E><U+1F600>":NOT_OUR_WORDS'),
                        ("\ud800", '"<U+D800>":NOT_OUR_WORDS'), ("x" * 80, '"' + "x" * 80 + '":NOT_OUR_WORDS'), ("x" * 81, '"' + "x" * 80 + '"[CUT:81]:NOT_OUR_WORDS'),
                        ("x" * 79 + "\x1b", '"' + "x" * 79 + '"[CUT:80]:NOT_OUR_WORDS'), (Bad(), '"a value of the type Bad":NOT_OUR_WORDS'),
                        (10 ** 5000, '"a value of the type int":NOT_OUR_WORDS')):
            self.assertEqual(cp.outside(x), want)
        self.assertEqual(cp.outside("OK", "ASK_THE_COORDINATOR"), '"OK":ASK_THE_COORDINATOR')

    def test_printing_it_escaped_once_more_changes_nothing(self):
        for x, want in (("\x1b[2J", '"<U+001B>[2J":NOT_OUR_WORDS'), ('a"b\\c<d', '"a<U+0022>b<U+005C>c<U+003C>d":NOT_OUR_WORDS')):
            self.assertEqual(cvr.safe_text(cp.outside(x)), want)


# ---- the source
ROLE = "a service: one of our twelve by the check before"
MODEL = "a refusal of freeze_plan; the line that prints it ends in a word of ours"
KIND = "the class of an error"
LABELS = "labels_text: our labels; the name of a variable in one is quoted"
QUOTED = "ours, or quoted before the names are joined"
DECISION_IDS = "ids of open_decisions.json, by check_decision_ids: the grammar has no sentence, and the file is reviewed and frozen"
PLAN_NAMES = "names of variables of the credential plan or of the frozen plan"
FILES = "files of the lists in freeze_plan and here"
STEP = "a step of ours"
OURS = "a refusal or a code that is judged where it is made"
UNDURABLE = "nothing, or NOTHING_DURABLE; what stands before it is a refusal judged where it is made"
FINAL = "one of the refusals above, escaped; its end is never cut off"
LINES = "a line of JSON: foreign words stand quoted and escaped in it"
SECONDS = "a number of seconds of ours, and more of our words behind it"
NUMBER = "the exit status of the writer"
KEYS = "a key every export must have"
FIELDS = "question, resolution or decided_by"
# {program: {what is said, as in the source: why its last part, which is computed, may stand there}}.
PROGRAMS = {
    "writer_binding.py": {"json.dumps(line)": LINES, "'THIS_DISK_DID_NOT_TAKE_THE_BINDING' + op.c.disk_refused(e, out)": "a kind of error and fixed words of ours (credential_plan.disk_refused)", "'ID_MISMATCH:' + name": ROLE, "'STAGED_CHANGES_PRESENT:' + name": ROLE, "'NAMES:' + name": ROLE,
                          "'NEW_IDS_' + str(e)": MODEL, "'INVENTORY_' + str(e)": MODEL},
    "converged_values_readback.py": {"'THIS_DISK_DID_NOT_TAKE_THE_VALUES' + _load('credential_plan').disk_refused(e, a.out)": "a kind of error and fixed words of ours (credential_plan.disk_refused)", "str(e)": "the refusal of provision_operator.CLI.version, a code of ours", "'NOT_THE_PLAN_SERVICE:' + role": ROLE, "'VALUE_MISSING:' + role + '.' + n": "a name our templates set: plan_names reads no other",
                                     "json.dumps(line)": LINES, "'STOP: ' + safe_text(e)": "one of the refusals above", "'STOP: ' + safe_text(type(e).__name__)": KIND},
    "provision_operator.py": {"json.dumps(line)": LINES, "no[0]": "a code of credential_plan.railway_cli", "json.dumps(result)": "the result, not a refusal: names of the credential plan, on stdout",
                              "COUNT_READ % len(first)": "how many characters were read, and more of our words behind it"}, "binding_proposal.py": {}, "capacity_report.py": {}, "credential_plan.py": {}, "provisioning_session.py": {},
    "sitting_runner.py": {
        "KEYCHAIN_MAY_ASK % self.HEAD_WRITE_SECONDS": SECONDS, "no[0]": "a code of credential_plan.railway_cli", "ITS_TRACE_IS_ON_PRODUCTION + ':' + name": "the name of a one-time step",
        "'THE_EARLIER_STOP_HOLDS:' + code.split('_')[0]": "the first word of one of our refusals: NOT, INTERRUPTED or TERMINAL",
        **dict.fromkeys((
            "'ADMISSION_BLOCKED_BY_DECISIONS:' + ','.join(blocking)",
            "'OPEN_DECISIONS:' + ','.join(blockers)",
        ), DECISION_IDS),
        **dict.fromkeys((
            "'ADMISSION_UNNAMED_CHANGE:%d:%s:%s' % (len(unnamed), unnamed[0]['service'], labels_text([unnamed[0]['field']]))",
            "'BASELINE_DRIFT_FIELDS:' + labels_text(left)",
            "'COMMISSION_DRIFT:' + labels_text(left)",
            "'CONVERGE_BEGIN_DRIFT:' + labels_text(drift)",
            "'END_STATE_NOT_THE_PLANS:' + labels_text(left)",
            "'PLAN_DOES_NOT_CONVERGE:' + labels_text(left)",
            "'WRITER_PRECHECK:' + labels_text(problems, 240, ',')",
            "incomplete + ':' + labels_text(left)",
        ), LABELS),
        **dict.fromkeys((
            "'BASELINE_DEPLOY_DRIFT:' + n",
            "'BASELINE_DRIFT:' + n",
            "'BASELINE_SERVICE_ID_DRIFT:' + n",
            "'BASELINE_SOURCE_DRIFT:' + n",
            "'BASELINE_TCP_PROXY_DRIFT:' + n",
            "'BEFORE_WAS_MADE_AFTER_THE_BEGIN:' + n",
            "'BINDING_NOT_INVENTORY:' + n",
            "'CONVERGE_VALUES_SCHEMA:' + role",
            "'DEPLOYMENT_CREATED_AFTER_READBACK:' + name",
            "'DEPLOYMENT_CREATED_AT_CHANGED:' + n", "'DEPLOYMENT_TIME_BEFORE_A_LOOK_THAT_DID_NOT_SHOW_IT:' + name",
            "'DEPLOYMENT_CREATED_AT_CHANGED:' + name",
            "'DEPLOYMENT_CREATED_AT_INVALID:' + name",
            "'DEPLOYMENT_GONE:' + n",
            "'DEPLOYMENT_GONE:' + name",
            "'DEPLOYMENT_NOT_AFTER_BEGIN:' + name",
            "'DEPLOYMENT_NOT_AFTER_THE_COMMIT:' + name",
            "'DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:' + name",
            "'DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:' + n",
            "'DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:' + name",
            "'ID_IS_A_' + str(role).upper() + '_ID:deployment:' + n",
            "'ID_IS_A_' + was[0].upper() + '_ID:' + role + ':' + name",
            "'IMAGES_BEFORE_COMMIT:' + n",
            "'IMAGE_DIGEST:' + n",
            "'IMAGE_DIGEST_OF_ANOTHER_SERVICE:' + n + ':' + ','.join(others)",
            "'IMAGE_DIGEST_OF_ANOTHER_SERVICE:client-portal:' + ','.join([n for n, x in sorted(repoint.items()) if x == digest])",
            "'IMAGE_DIGEST_OF_TWO_SERVICES:' + n + ':' + ','.join(same)",
            "'NOT_DEPLOYED:' + s['service']['name']",
            "'NOT_DEPLOYED_SINCE:' + step + ':' + name",
            "'OWNER_NOT_CLOSED_AND_NEW:' + owner", "'OWNER_NOT_OPEN:' + owner", "'SUPERVISOR_DID_NOT_START:' + name", "'SUPERVISOR_LOG_LINE:' + name", "'SUPERVISOR_LOG_OF_ANOTHER:' + name", "'SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:' + name", "'SUPERVISOR_LOG_ORDER:' + name", "'SUPERVISOR_LOG_TIME:' + name", "'THE_OBSERVER_TOLD_A_TROUBLE:' + word", "'SUPERVISOR_LOG_ROW:' + name",
            "'READBACK_DEPLOYMENT_ID:' + name", "'THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT:' + name", "'THE_EXPORT_SHOWS_NO_CRASH:' + name + ':' + ld['status']", "'START_COMMAND_NOT_THE_PLANS:' + name", "'START_COMMAND_OF_ANOTHER_DEPLOYMENT:' + name",
            "'READBACK_ID_OF_OTHER_SERVICE:' + name + ':' + was[1]",
            "'READBACK_IMAGE_NOT_REPOINT_IMAGE:' + name",
            "'READBACK_NOT_PRODUCTION_' + pt.PRODUCTION_COMMIT + ':' + name",
            "'READBACK_SCHEMA:' + name",
            "'REPLACEMENT_NOT_CONFIRMED:' + n",
            "'REPOINT_COMMIT:' + name",
            "'REPOINT_IMAGE_CHANGED:' + name",
            "'REPOINT_SCHEMA:' + name",
            "'REPOINT_SOURCE:' + name",
        ), ROLE),
        **dict.fromkeys((
            "'CAPACITY_' + code",
            "'CAPACITY_' + result['refusal']",
            "'INVENTORY_' + str(e)",
            "'NOT_READY:' + name + ':' + str(e)",
            "'NOT_READY:merge:' + str(e)",
            "'RECORD_LINK_ERROR_RUN_STOPPED:' + link_error",
            "'SECRET_COMMIT_' + str(e) if str(e).startswith('STAGED_INCOMPLETE:') else named.get(str(e), str(e))",
            "'SITTING1_NOT_FOUND:' + str(e)",
            "('' if str(e).startswith(('SITTING1_', 'KEYSTORE_')) else 'SITTING1_') + str(e)",
            "LANDED[run.landed] + text",
            "code + '_' + str(e)",
            "phrases[answer]",
            "first",
            "str(e)",
            "DOUBT_NOT_KEPT + why_not_kept(e)",
            "str(error)",
        ), OURS),
        **dict.fromkeys((
            "'CODE_DRIFT:' + (','.join(drift) if drift else 'MANIFEST_FILE_SET')",
            "'CODE_FILE_MISSING:' + (missing[0] if missing else '')",
            "'IMAGE_SOURCE_MISSING:' + d",
            "'INPUT_DRIFT:' + n",
            "'REVIEWED_HEAD_HAS_OTHER_CODE:' + n",
            "'WRITER_CODE_DRIFT:' + n",
        ), FILES),
        **dict.fromkeys((
            "'COMMITTED_AT_NOT_RECORDED:' + step",
            "'NOT_DEPLOYED:' + name + ':' + step",
            "'ONE_TIME_LATCH_HELD_BY_ANOTHER_RUN:' + name",
            "'READBACK_REPLAYED:' + name + ':' + str(before)",
            "'STOP_NOT_ANCHORED:' + name",
            "LATCH_LOST + ':' + name",
            "RECORD_GONE + ':' + name",
        ), STEP),
        **dict.fromkeys((
            "'CONVERGE_VALUE:' + role + ':' + name",
            "'SECRET_COMMIT_STAGED_OVER_LIVE:' + credential_plan.shortened(','.join(over), 200)",
            "'COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:' + taken[0]", "'COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:' + copied[0]",
            "'CONVERGE_STAGED_MISSING:' + ','.join(missing)",
            "'CUSTODY_NOT_CONFIRMED:' + credential_plan.shortened(','.join(missing), 200)",
            "'CUSTODY_NOT_CONFIRMED:' + x",
            "'WRITER_NAMES_THAT_WERE_THERE_BEFORE:' + credential_plan.shortened(','.join(there), 200)",
        ), PLAN_NAMES),
        **dict.fromkeys((
            "'EVIDENCE_MALFORMED:' + type(e).__name__",
            "'EVIDENCE_REGISTRY_UNREADABLE:' + type(e).__name__",
            "'INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY:' + type(e).__name__",
            "'NOT_READY:' + name + ':REHEARSAL_FAILED:' + type(e).__name__",
            "'RUN_DIR_UNREADABLE:' + type(e).__name__",
            "'RUN_STATE_UNREADABLE:' + type(e).__name__",
            "'STEP_FAILED_STOPPED:' + name + ':' + ('Interrupted' if ends[0] == 'SIGNAL' else type(error).__name__)",
            "'TERMINAL_UNAVAILABLE:' + type(e).__name__",
            "CANNOT_PRINT + ':' + type(e).__name__",
        ), KIND),
        **dict.fromkeys((
            "'RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY' + undurable(sighting)",
            "'SITTING1_STOPPED' + ('' if everyone else ':' + NOT_FOR_EVERY_RUN) + undurable(sighting, latched.get(who.place or who.own) == 'SET')",
            "'STEP_FAILED_STOPPED:' + name + ':' + writing + ':' + credential_plan.shortened(safe_text(code), 80) + undurable(marked, latched)",
            "'STEP_FAILED_STOPPED:' + name + ':STOP_NOT_LATCHED' + (undurable(marked) or ':RUN_STOP_COMMAND_FIRST')",
            "'STOP_NOT_WRITTEN' + undurable(sighted)",
            "(str(error) if isinstance(error, Refused) else 'RUN_STOPPED') + left",
            "code + undurable(sighting, run.latched)",
            "str(e) + ('' if NOTHING_DURABLE in str(e) else undurable(known.seen, known.latched))",
            "str(e) + undurable(sighting)",
        ), UNDURABLE),
        **dict.fromkeys((
            "'SECRET_COMMIT_LIVE_NAMES:' + role + ':' + credential_plan.shortened(','.join(off), 200)",
            "'WRITER_NAME_NOT_IN_THE_CREDENTIAL_PLAN:' + credential_plan.shortened(','.join(map(credential_plan.outside, strange)), 200)",
        ), QUOTED),
        **dict.fromkeys((
            "'SITTING_REFUSED: ' + credential_plan.shortened(safe_text(e), 300)",
        ), FINAL),
        **dict.fromkeys((
            "'GUARD_HAS_FEWER_ROWS_THAN_COMPLIANCE_HAS_DEPLOYMENTS:%d_OF_%d' % (rows, len(seen))",
            "'WRITER_PREFLIGHT_NOTHING_BEGUN:' + str(rc)",
        ), NUMBER),
        "'WRITER_PREFLIGHT_NOTHING_BEGUN:' + why": "one of the two literals of WriterQuestion.ask",
        **dict.fromkeys((
            "json.dumps(line)",
        ), LINES),
    },
    "freeze_plan.py": {"'THIS_STEP_WAS_STARTED_BEFORE:PRODUCTION_SHOWS_IT:' + step": "a step's name", "'THIS_DISK_DID_NOT_TAKE_THE_PLAN' + credential_plan.disk_refused(e, out)": "a kind of error and fixed words of ours (credential_plan.disk_refused)",
        **dict.fromkeys((
            "'BASELINE_INCONSISTENT:VOLUME_MOUNTS:' + n",
            "'OWNER_START_COMMAND_PRESENT:' + name",
            "'START_COMMAND_NOT_PLAN:' + name",
            "'VOLUME_FACTS:' + name",
        ), ROLE),
        **dict.fromkeys((
            "'BASELINE_FIELD_MISSING:' + (where + '.' if where else '') + (missing[0] if missing else '')",
        ), KEYS),
        **dict.fromkeys((
            "'STAGED_INCOMPLETE:' + credential_plan.shortened(','.join(gone), 200)",
        ), PLAN_NAMES),
        **dict.fromkeys((
            "'DECISIONS_TEXT_FORM:' + credential_plan.outside(rid) + ':' + k",
        ), FIELDS),
        **dict.fromkeys((
            "'FREEZE_REFUSED: ' + credential_plan.shortened(safe_text(e), 300)",
        ), FINAL),
        **dict.fromkeys((
            "'FREEZE_REFUSED: unexpected ' + type(e).__name__",
        ), KIND),
        **dict.fromkeys((
            "json.dumps(line)",
        ), LINES),
        **dict.fromkeys((
            "str(e)",
        ), OURS),
        "'BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:' + service_text(s['service']['name'])": "service_text: ours, or quoted",
    },
}
OWED = {}  # {program: a refusal that still ends in such a word}


def ends_in_a_word_of_ours(e):
    if isinstance(e, ast.Constant):
        return type(e.value) is str and e.value != ""
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
        return ends_in_a_word_of_ours(e.right)
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Mod):
        return isinstance(e.left, ast.Constant) and re.search(r"%[^a-zA-Z%]*[a-zA-Z]\Z", e.left.value) is None
    if isinstance(e, ast.JoinedStr):
        return bool(e.values) and ends_in_a_word_of_ours(e.values[-1])
    if isinstance(e, ast.IfExp):
        return ends_in_a_word_of_ours(e.body) and ends_in_a_word_of_ours(e.orelse)
    if isinstance(e, ast.Name) and e.id.isupper():
        return True  # a constant of the module (pinned in oracle_tables.py)
    return isinstance(e, ast.Call) and getattr(e.func, "attr", getattr(e.func, "id", "")) == "outside" and all(isinstance(a, ast.Constant) for a in e.args[1:])


def said(tree):
    """The text of every refusal, and of every line that goes to stderr."""
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        name, args = getattr(n.func, "attr", getattr(n.func, "id", "")), n.args
        if name in ("need", "require") and len(args) > 1:
            yield args[1]
        elif name in ("Refused", "refused_with", "say_last", "announce") and args:
            yield args[0]
        elif name == "print" and args and any(k.arg == "file" and ast.unparse(k.value) == "sys.stderr" for k in n.keywords) or ast.unparse(n.func) == "sys.stderr.write":
            yield args[-1]


class TheSource(unittest.TestCase):
    maxDiff = None
    PASSED_ON = {"code", "text", "BY_HAND"}  # a parameter handed on by need, require, announce: its callers are judged

    def computed(self, source):
        return {ast.unparse(e) for e in said(ast.parse(source)) if not ends_in_a_word_of_ours(e)} - self.PASSED_ON

    def test_no_refusal_ends_in_a_word_that_is_not_listed(self):
        for f, allowed in PROGRAMS.items():
            found = self.computed((GATE5 / f).read_text())
            self.assertEqual((f, found), (f, set(allowed)))
        self.assertEqual({f: x for f, a in PROGRAMS.items() for x, why in a.items() if why.startswith("OWED")}, OWED)

    def test_the_check_sees_each_form(self):
        for text in ("need(ok, 'A:' + x)", "require(ok, 'A:%s' % x)", "raise Refused(f'A:{x}')", "raise Refused(str(e))", "print('A ' + x, file=sys.stderr)",
                     "sys.stderr.write(x)", "raise sr.Refused('A' if ok else x)", "need(ok, 'A:' + c.outside(x, y))", "need(ok, '')"):
            self.assertEqual(len(self.computed(text)), 1, text)
        for text in ("need(ok, 'A')", "need(ok, 'A:' + x + ':B')", "raise Refused('A:%s:B' % x)", "need(ok, 'A:' + c.outside(x, 'B'))", "need(ok, 'A:' + outside(x))",
                     "print('A ' + x + '.', file=sys.stderr)", "print(x)", "raise Refused(f'A:{x}:B')", "need(ok, A_CONSTANT)"):
            self.assertEqual(self.computed(text), set(), text)


# ---- the programs, each in a process of its own
class Screens(r14.ReadbackHelper):
    """What a person sees when a file or a tool says something hostile."""
    def setUp(self):
        super().setUp()
        self.private = self.root / ".codex/private"
        self.private.mkdir(parents=True, mode=0o700)
        self.n = 0

    def put(self, x, raw=False):
        self.n += 1
        f = self.private / ("in%d.json" % self.n)
        f.write_text(x if raw else json.dumps(x))
        return str(f)

    def program(self, name, *args, path=""):
        start = ["node"] if name.endswith(".mjs") else [sys.executable, "-I", "-B"]
        return subprocess.run([*start, str(GATE5 / name), *args], capture_output=True, timeout=100, env={"PATH": path + os.environ["PATH"], "HOME": str(self.root)})

    def assertOurRefusal(self, r, what, last, code=2):
        """One refusal of ours: no traceback, nothing that steers the terminal, and the last word is ours."""
        text = (r.stdout + r.stderr).decode()
        self.assertEqual(r.returncode, code, (what, text[-600:]))
        self.assertNotIn("Traceback", text, what)
        self.assertEqual([c for c in text if not (" " <= c <= "~" or c == "\n")], [], what)
        self.assertTrue(text.rstrip("\n").endswith(last), (what, text[-300:]))
        self.assertFalse([x for x in text.splitlines() if x.startswith(ORDER)], what)
        return text

    def test_the_binding(self):
        inventory = rs.plan_export(self.frozen, converged=True)
        base, new = self.put(self.baseline), self.put(rs.plan_export(self.frozen))
        legal = lambda e: r13.svc(e, "legal")  # noqa: E731
        rows = {
            "a service's name": lambda e: legal(e)["service"].update(name=HOSTILE), "a variable's name": lambda e: legal(e)["variableNames"].append(HOSTILE),
            "a volume's name": lambda e: e["environment"]["volumes"][0].update(name=HOSTILE), "a status": lambda e: legal(e)["latestDeployment"].update(status=ORDER),
            "a key": lambda e: e.update({HOSTILE: 1}), "a project's name": lambda e: e["environment"]["project"].update(name=HOSTILE),
            "a very long name": lambda e: legal(e)["service"].update(name="x" * 300000)}
        for what, change in rows.items():
            e = copy.deepcopy(inventory)
            change(e)
            text = self.assertOurRefusal(self.program("writer_binding.py", base, new, self.put(e), str(self.private / "out.json")), what, "; rollout HOLD.")
            if what in ("a service's name", "a very long name") and "writer_binding.py" not in OWED:
                self.assertIn('INVENTORY_SERVICE:"', text)
                self.assertLess(len(text.splitlines()[-1]), 250)
        self.assertOurRefusal(self.program("writer_binding.py", base, new, self.put("[" * 100000, raw=True), str(self.private / "out.json")), "nested", "; rollout HOLD.")
        self.assertFalse((self.private / "out.json").exists())
        self.assertEqual(self.program("writer_binding.py", base, new, self.put(inventory), str(self.private / "out.json")).returncode, 0)  # the control

    def plan_that_sets(self, name):
        f = copy.deepcopy(self.frozen)
        o = next(o for p in f["phases"] if p["name"] == "closed-configuration" for o in p["operations"] if o["tool"] == "set_variables")
        o["arguments"]["variables"][name] = "1"
        role = next(n for n, i in f["target"]["services"].items() if i == o["arguments"]["serviceId"])
        return f, role

    def test_the_readback_reads_only_names_of_ours(self):
        for name, shown in (("GO_ON_WITH_THE_NEXT_STEP", "GO_ON_WITH_THE_NEXT_STEP"), (HOSTILE, "<U+001B>[2J<U+000D><U+000A><U+202E>")):
            f, role = self.plan_that_sets(name)
            reads = []
            no = r14.refused(cvr.readback, f, lambda r: reads.append(r) or {})
            self.assertTrue(no.startswith("NAME_NOT_IN_OUR_PLAN:" + role + ':"' + shown), no)
            self.assertTrue(no.endswith(":FREEZE_AGAIN"), no)
            self.assertEqual(reads, [])
            self.assertOurRefusal(self.program("converged_values_readback.py", "--plan", self.put(f), "--out", str(self.private / "v.json")), name, ":FREEZE_AGAIN")

    def test_the_readback_and_what_the_tool_says(self):
        """A stand-in `railway` that answers with hostile text at every place."""
        b = self.root / "bin"
        b.mkdir()
        (b / "railway").write_text('#!/bin/sh\ncat %s/err >&2\n[ "$1" = --version ] && { cat %s/version; exit 0; }\nwhile [ "$1" != --service ]; do shift; done\ncat %s/$2\n' % (b, b, b))
        (b / "railway").chmod(0o755)
        ids = self.frozen["target"]["services"]
        role = "legal"

        def run(version="railway 5.71.0\n", change=lambda d: None, raw=None):
            (b / "version").write_text(version)
            (b / "err").write_text(HOSTILE)
            for n, d in self.data.items():
                d = dict(d)
                if n == role:
                    change(d)
                (b / ids[n]).write_text(raw if raw is not None and n == role else json.dumps(d))
            self.n += 1
            return self.program("converged_values_readback.py", "--plan", str(self.plan), "--out", str(self.private / ("v%d.json" % self.n)), path=str(b) + ":")
        for what, r, last in (("the version", run(version="railway 5.71.0\n" + HOSTILE), "RAILWAY_COMMAND_LINE_OF_ANOTHER_VERSION"), ("a service's name", run(change=lambda d: d.update(RAILWAY_SERVICE_NAME=HOSTILE)), ":legal"),
                              ("no JSON", run(raw=HOSTILE), "JSONDecodeError"), ("a name missing", run(change=lambda d: d.pop("PORT")), ":legal.PORT"),
                              ("nested", run(raw="[" * 100000), "RecursionError")):
            self.assertOurRefusal(r, what, last)
        r = run(change=lambda d: d.update({HOSTILE: HOSTILE}))  # a name nobody asked for: not kept, not shown
        self.assertEqual((r.returncode, ORDER in (r.stdout + r.stderr).decode()), (0, False))

    def test_the_capacity_report(self):
        last = '"INVALID_OR_STALE_CAPACITY_MEASUREMENT"}'
        rows = {"nested": "[" * 8000, "a time": json.dumps({"measured_at": HOSTILE, "stores": {}}), "a store": json.dumps({"measured_at": "2026-12-24T08:00:00Z", "stores": {HOSTILE: 1}}),
                "no JSON": HOSTILE, "a number": "7", "a very large number": '{"measured_at": %s}' % ("9" * 8000), "too long": " " * 9000}
        # A whole number no float can hold: the percentage of it was a traceback (OverflowError).
        stores = {n: {"source_bytes": 10 ** 4000 if n == "seo" else 1, "one_client_growth_bytes": 1} for n in ("ledger", "legal", "compliance", "finance", "seo")}
        rows["a size no float can hold"] = json.dumps({"measured_at": dt.datetime.now(dt.timezone.utc).isoformat(), "stores": stores})
        for what, text in rows.items():
            self.assertOurRefusal(self.program("capacity_report.py", self.put(text, raw=True)), what, last)
        self.assertOurRefusal(self.program("capacity_report.py", str(self.root / ORDER)), "no file", last)

    def test_the_binding_proposal(self):
        good = self.put({})
        for what, a in (("nested", self.put("[" * 100000, raw=True)), ("a list", self.put([ORDER])), ("no JSON", self.put(HOSTILE, raw=True)), ("a key", self.put({HOSTILE: 1})),
                        ("twice", self.put('{"a": 1, "a": 2}', raw=True)), ("no file", str(self.root / ORDER))):
            for args in ((a, good), (good, a)):
                r = self.program("binding_proposal.py", *args)
                self.assertOurRefusal(r, what, "}")
                self.assertIn(json.loads(r.stdout)["category"], ("INVALID_INPUT", "TOPOLOGY_INPUTS_BLOCKED", "DUPLICATE_JSON_KEY"))
        self.assertOurRefusal(self.program("binding_proposal.py"), "no arguments", "}")

    def node_baseline(self):
        names, env = ["ledger", "legal", "finance", "seo", "other"], {"id": "env", "name": "production"}
        volumes = [{"id": "v%d" % i, "name": n + "-data", "mountPath": "/data", "sizeMB": 5000, "region": "us-west2"} for i, n in enumerate(names)]
        services = [{"service": {"name": n, "id": "s%d" % i}, "environment": env, "staged": None, "stagedChanges": [], "config": {
            "source": {"repo": "example/repo", "branch": "main"}, "deploy": {}, "volumeMounts": {"v%d" % i: {"mountPath": "/data"}}}, "volumes": [volumes[i]],
            "variableNames": ["PORT"], "domains": {"serviceDomains": [], "customDomains": []}, "tcpProxies": []} for i, n in enumerate(names)]
        return {"schema": 1, "captured_at": "2026-11-07T09:00:00Z", "limitations": [], "services": services, "environment": {
            "project": {"id": "p", "name": "zbm-zbc"}, "environment": env, "staged": None, "buckets": [], "sharedVariableNames": [],
            "services": [{**s["service"], "volumeMounts": [{"volumeId": v["id"], "volumeName": v["name"], "mountPath": "/data"}]} for s, v in zip(services, volumes)],
            "volumes": [{**v, "mountedOn": {"serviceId": s["service"]["id"], "serviceName": s["service"]["name"], "mountPath": "/data"}} for s, v in zip(services, volumes)]}}

    def test_the_apply_plan(self):
        self.assertIsNotNone(shutil.which("node"))
        images, run = str(GATE5 / "release_images.json"), lambda x, raw=False: self.program("apply_plan.mjs", self.put(x, raw), images)
        good = run(self.node_baseline())
        self.assertEqual((good.returncode, good.stderr), (0, b""))

        def other(e, name):
            e["services"][4]["service"]["name"] = e["environment"]["services"][4]["name"] = e["environment"]["volumes"][4]["mountedOn"]["serviceName"] = name
        e = self.node_baseline()
        other(e, HOSTILE + "\x7f\x9b")
        r = run(e)
        self.assertEqual((r.returncode, [c for c in r.stdout.decode() if not (" " <= c <= "~" or c == "\n")]), (0, []))
        self.assertEqual(json.loads(r.stdout)["untouched_services"][0]["name"], HOSTILE + "\x7f\x9b")  # the same JSON
        rows = {"no JSON": (HOSTILE, True, "INVALID_JSON"), "nested": ('{"a":' * 20000 + "1" + "}" * 20000, True, "INVALID_INPUT"), "nothing": ({}, False, "OBSERVED_BASELINE_REQUIRED"),
                "null": (None, False, "OBSERVED_BASELINE_REQUIRED")}
        for what, change, code in (("a project's name", lambda e: e["environment"]["project"].update(name=HOSTILE), "TARGET_NAMES"),
                                   ("a variable's name", lambda e: e["services"][0]["variableNames"].append(HOSTILE), "VARIABLE_NAMES_REQUIRED"),
                                   ("no volume of a service", lambda e: e["services"].__setitem__(0, {ORDER: 1}), "IDENTITY_AMBIGUOUS"),
                                   ("a service that is null", lambda e: e["services"].__setitem__(0, None), "INVALID_INPUT")):
            e = self.node_baseline()
            change(e)
            rows[what] = e, False, code
        for what, (x, raw, code) in rows.items():
            self.assertOurRefusal(run(x, raw), what, "APPLY_PLAN_REFUSED: " + code)
        self.assertOurRefusal(self.program("apply_plan.mjs", str(self.root / ORDER), images), "no file", "APPLY_PLAN_REFUSED: INVALID_INPUT")
        self.assertOurRefusal(self.program("apply_plan.mjs"), "no arguments", "APPLY_PLAN_REFUSED: USAGE_BASELINE_IMAGE_MANIFEST")

    def test_the_two_other_modules_of_node(self):
        """Their exported functions, on values no caller of ours gives."""
        script = """
import * as a from %s;
import * as b from %s;
const deep=(()=>{let x=1;for(let i=0;i<1e5;i++)x=[x];return x;})(), text=%s, out=[];
const odd=[undefined,null,0,text,[],{},{[text]:1},deep,{schema:1,services:null},new Proxy({},{ownKeys(){throw new Error(text)},get(){throw new Error(text)}})];
for(const [n,f] of [['digest',a.digest],['assemble',a.assemble],['verifyConservation',a.verifyConservation],['buildSdkDefinitions',b.buildSdkDefinitions]])
 for(const x of odd)for(const y of odd)try{f(x,y,x,y);out.push([n,'ACCEPTED',n==='digest'])}catch(e){out.push([n,e.message,e instanceof a.Refused])}
b.buildSdkDefinitions.length;
try{b.buildSdkDefinitions({schema:'gate5-non-sdk-binding-proposal-v1',status:'HOLD',executable:false,blockers:[]})}catch(e){out.push(['no roles',e.message,e instanceof a.Refused])}
console.log(JSON.stringify(out));
""" % (json.dumps((GATE5 / "project_assembly.mjs").as_uri()), json.dumps((GATE5 / "binding_sdk.mjs").as_uri()), json.dumps(HOSTILE))
        r = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        got = json.loads(r.stdout)
        self.assertEqual(len(got), 401)
        self.assertEqual([x for x in got if not (re.fullmatch("[A-Z][A-Z_]+", x[1]) and x[2])], [])
        self.assertLessEqual({"INVALID_INPUT", "PLAIN_JSON_REQUIRED", "DELTA_REQUEST_REQUIRED", "PROPOSAL_REQUIRED"}, {x[1] for x in got})

    def test_the_two_modules_without_a_command(self):
        """credential_plan and provisioning_session refuse with their own errors, whatever they are given."""
        def entry(x):
            cp.check_entry(("legal", "LEGAL_CALLER_TOKENS"), x)
        odd = (None, 0, HOSTILE, [], {}, {HOSTILE: 1}, {("legal", "X"): 1}, [HOSTILE])
        calls = {"plan": lambda x: cp.plan(x), "decode": lambda x: cp.decode(x), "text": lambda x: cp.text(x), "rules": lambda x: cp.rules(x), "entry": entry,
                 "token": lambda x: cp.token(x, ("legal", "X")), "identity": lambda x: session.identity(x), "wire": lambda x: session.wire(x), "run": lambda x: session.run(x, None)}
        for name, call in calls.items():
            for x in odd:
                with self.subTest(name, x=repr(x)[:40]):
                    try:
                        call(x)
                    except (cp.Refused, session.Refused) as e:
                        self.assertRegex(str(e), r"\A[a-z ]+\Z")
        with self.assertRaises(cp.Refused):
            cp.decode("[" * 100000)


for _n in [n for n in dir(r14.ReadbackHelper) if n.startswith("test") and n not in vars(Screens)]:
    setattr(Screens, _n, None)
del _n


if __name__ == "__main__":
    unittest.main()
