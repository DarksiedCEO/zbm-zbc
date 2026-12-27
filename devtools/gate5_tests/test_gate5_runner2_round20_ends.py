"""Round 20 (REDESIGN of what may end a run; brief gate5-runner2-round20.md, R1): one closed table of causes, one function that ends a
run, and every place that calls it or catches an exception, listed here. Then: evidence is claimed before the commit, in every
order; damage needs two reads; what gave no answer ends nothing and passes nothing. Synthetic data only."""
import ast
import collections
import contextlib
import errno
import io
import json
import os
import shutil
import sys
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import provision_operator as po  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
from table_pins import K  # noqa: E402

refused = r13.refused
TREE = ast.parse((GATE5 / "sitting_runner.py").read_text())
STEPS = [s["name"] for s in K.sitting_runner.STEPS]
NOBLOCK = lambda: patch.object(sr, "open_blockers", lambda n: [])  # noqa: E731

# cause -> class. operator: a person said stop. fact: evidence that was read says something fatal. begun: a change that cannot be
# taken back was started and its outcome is unknown. Round 22: damage is no cause.
CAUSES = {"STOP_SEEN": "operator", "STOP_COMMAND": "operator", "OPERATOR_FAIL": "operator", "SIGNAL": "operator", "SITTING1_STOPPED": "operator",
          "RAILWAY_CONFIG_APPLY_USED": "fact", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD": "fact",
          "RECORD_UNCERTAIN": "begun", "WRITER_UNFINISHED": "begun"}
# every call that ends a run, and every one that makes a stop durable for a cause or a computed source: (function, as written)
HALTS = {("sitting1_goes_on", "'SITTING1_STOPPED'"), ("Run._commit", "'RECORD_UNCERTAIN'"), ("Run._commit", "'STOP_SEEN'"), ("Run.append", "'STOP_SEEN'"),
         ("_close_locked", "'OPERATOR_FAIL' if reason is None else 'WRITER_UNFINISHED'"), ("_run_writer", "'STOP_SEEN'"),
         ("_run_writer", "'WRITER_UNFINISHED'"), ("end_or_leave", "*ends"), ("guard_doubt", "phrases[answer]"),
         ("sitting1_bound.__enter__", "'SITTING1_STOPPED'"),
         ("_stop", "'STOP_COMMAND'"), ("stop_seen", "'STOP_SEEN'")}
SEEN = {("_close_locked", "decided='OPERATOR_FAIL'"), ("halt", "decided=cause"), ("latch_read", "found=('KEY_STORE',),of=run_id,who=who"), ("load_chain", "found=('CHAIN',)"),
        ("_key_store_first", "found=('CHAIN',),of=x,who=who"), ("_key_store_first", "found=('KEY_STORE',),of=x,who=who"), ("_key_store_first", "who=who"),
        ("status.look", "found=tuple(found),of=here[0].place or here[0].own,who=here[0]"), ("sitting1_is_stopped", "who=who"), ("sitting1_goes_on", "who=who,found=('KEY_STORE',) if latched else ()"),
        ("Run.sighted", "who=self.own_place()"), ("_stop", "decided='STOP_COMMAND'"),
        ("stop_without_the_records", "decided='STOP_COMMAND',who=who"), ("left_the_question", "who=who,found=('KEY_STORE',) if 'SET' in latched.values() else ()")}  # round 21 (J6): the same typed stop; no record can be written


def nodes(tree=TREE, where=()):
    for c in ast.iter_child_nodes(tree):
        yield c, ".".join(where)
        yield from nodes(c, (*where, c.name) if isinstance(c, (ast.FunctionDef, ast.ClassDef)) else where)


class OneFunctionEnds(unittest.TestCase):
    maxDiff = None

    def test_the_causes(self):
        self.assertEqual({c: kind for c, (kind, _) in K.sitting_runner.ENDS.items()}, CAUSES)
        for cause in ("KEYSTORE_READ_FAILED", "EVIDENCE_REGISTRY_BUSY", "RUN_LOCKED", "WRITER_TIMEOUT", "CANNOT_PRINT", "x"):
            self.assertEqual(refused(sr.halt, None, "merge", cause), "CAUSE_WITHOUT_A_ROW")
            self.assertEqual(refused(sr.stop_sighted, Path("/x"), "w", decided=cause), "CAUSE_WITHOUT_A_ROW")

    def test_every_place_that_ends_a_run(self):
        halts, seen = collections.Counter(), collections.Counter()
        for n, where in nodes():
            name = getattr(n.func, "id", "") if isinstance(n, ast.Call) else ""
            if name == "halt":
                halts[where, ast.unparse(n.args[2])] += 1
            elif isinstance(n, ast.Call) and "sighted" in (getattr(n.func, "id", ""), getattr(n.func, "attr", "")) or name == "stop_sighted":
                more = [k for k in n.keywords if k.arg not in ("run_id", None)]  # whose marker: round22_proof
                if more:
                    seen[where, ",".join(k.arg + "=" + ast.unparse(k.value) for k in more)] += 1
        self.assertEqual((dict(halts), dict(seen)), (dict.fromkeys(HALTS, 1), dict.fromkeys(SEEN, 1)))

    def test_nothing_else_writes_a_stop(self):
        """The latch, the STOP file, a marker and a STOP or FAIL record are written by these functions only."""
        writers = collections.defaultdict(set)
        for n, where in nodes():
            if isinstance(n, ast.Call):
                f = getattr(n.func, "id", getattr(n.func, "attr", ""))
                if f in ("write_stop", "latch_stop", "_mark_stop", "set_stop") or (f == "append" and len(n.args) > 1 and getattr(n.args[1], "value", "") in ("STOP", "FAIL")):
                    writers[f].add(where)
        self.assertEqual(writers, {"write_stop": {"halt", "stop_without_the_records"}, "latch_stop": {"halt"}, "_mark_stop": {"stop_sighted"}, "append": {"halt"},
                                   "set_stop": {"latches", "latch_stop"}})  # a stop that is already seen gets its latch

    def test_every_except_clause(self):
        """Function -> what it catches and whether the exception goes on (raise) or is answered. A new one fails here."""
        got = collections.defaultdict(list)
        for n, where in nodes():
            if isinstance(n, ast.ExceptHandler):
                does = "raise" if any(isinstance(x, ast.Raise) for x in ast.walk(n)) else "answer"
                got[where].append((ast.unparse(n.type) if n.type else "*") + " " + does)
        self.assertEqual(dict(got), CLAUSES)

    def test_the_decision_about_an_exception(self):
        class Run(types.SimpleNamespace):
            def status(self, n):
                return self.step

        def run(step=None, pending=None, released=False, halted=False):
            return Run(step=step, chain=types.SimpleNamespace(pending=pending), writer_released=released, halted=halted)
        sig, code = sr.Interrupted(15), sr.Refused("KEYSTORE_READ_FAILED")
        for r, error, want in ((None, code, None), (run(), code, None), (run("UNKNOWN"), code, None), (run("UNKNOWN"), OSError(5, "x"), None),
                               (run("UNKNOWN"), KeyboardInterrupt(), None), (run("UNKNOWN", pending=(2, "PASS")), code, "RECORD_UNCERTAIN"),
                               (run(pending=(1, "UNKNOWN")), OSError(5, "x"), "RECORD_UNCERTAIN"), (run("UNKNOWN", released=True), code, "WRITER_UNFINISHED"),
                               (run("UNKNOWN"), sig, "SIGNAL"), (run(), sig, None), (run(pending=(1, "UNKNOWN")), sig, "SIGNAL"),
                               (run("UNKNOWN", pending=(2, "PASS"), halted=True), code, None)):
            got = sr.ends_for(r, "merge", error)
            self.assertEqual(got and got[0], want, (vars(r) if r else None, error))


CLAUSES = {
    "": ["Exception answer", "BaseException raise", "SystemExit raise", "Refused raise", "BaseException raise"],
    "Command.__enter__": ["OSError raise", "Refused raise", "BaseException raise"],
    "Command.__exit__": ["Refused raise", "Refused raise", "Refused raise"],
    "Rehearsal.write_secrets": ["(provision_operator.Refused, credential_plan.Refused) raise"], "Run._anchor": ["Refused raise"],
    "Run._commit": ["Refused raise", "Refused answer", "FileExistsError raise", "OSError raise"], "Run._sync_record": ["OSError raise"],
    "Run._take_back": ["Refused answer"], "Run.append": ["Refused answer", "Refused raise"], "RunLock.__enter__": ["OSError raise"],
    "StopWatch.look": ["Refused answer"], "WriterQuestion.ask": ["BrokenPipeError raise"], "_begin": ["BaseException raise"],
    "_close": ["BaseException answer"], "_drop": ["FileNotFoundError answer", "OSError answer"], "_git": ["UnicodeDecodeError raise"],
    "_key_store_first": ["Refused answer", "Refused answer", "Refused answer", "Refused answer"],
    "_kill_group": ["(ProcessLookupError, PermissionError) answer", "subprocess.TimeoutExpired answer"],
    "_mark_stop": ["FileExistsError answer", "OSError answer", "OSError answer"], "_run_writer": ["Refused raise", "Refused answer"],
    "_stop": ["Refused raise", "OSError answer", "(Refused, OSError) answer"], "_there": ["OSError answer"],
    "_there_by_path": ["FileNotFoundError answer", "OSError answer"], "_tmp_with": ["BaseException raise"],
    "_verify_kind": ["freeze_plan.Refused raise", "(ValueError, TypeError, AttributeError, KeyError) raise", "Refused raise"],
    "_wait_watching_stop": ["subprocess.TimeoutExpired raise"], "after_the_one_shot": ["Refused raise"], "all_damage.read": ["Refused answer"],
    "ask": ["(EOFError, UnicodeError) raise", "Refused raise", "(OSError, ValueError, AttributeError) raise"],
    "baseline_check": ["Refused raise", "freeze_plan.Refused raise", "(KeyError, TypeError, AttributeError, ValueError, IndexError) raise"],
    "begin": ["Interrupted raise", "Refused raise"], "begun_there": ["Refused answer", "(Refused, RecursionError) answer"],
    "binding_check": ["(provision_operator.Refused, ValueError, TypeError, KeyError, AttributeError) raise", "freeze_plan.Refused raise"],
    "bounded_read": ["(OSError, TypeError, ValueError) raise", "OSError raise"], "can_begin_here": ["Refused answer"],
    "canonical_instant": ["(ValueError, OverflowError) raise"], "claim_held": ["FileExistsError raise"],
    "clock_was_ahead": ["(OSError, Refused) answer"], "confirm": ["Refused raise"], "confirm_custody": ["Refused raise"],
    "confirm_decisions": ["freeze_plan.Refused raise"], "confirm_replaced": ["Refused raise"],
    "create_manifest": ["(Refused, ValueError) raise", "Refused raise", "FileExistsError raise", "OSError raise"],
    "decisions_obj": ["freeze_plan.Refused raise"], "deployed_and_running": ["Refused raise"], "deployed_and_running.other": ["Refused raise"],
    "doubt_files": ["OSError raise"], "doubts_of_sitting1": ["(Refused, OSError) answer"],
    "every_directory": ["FileNotFoundError answer", "OSError answer"], "exists": ["FileNotFoundError answer"],
    "export_for": ["freeze_plan.Refused raise", "(KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError, RecursionError) raise"],
    "for_each": ["Refused raise"], "group_gone": ["ProcessLookupError answer", "PermissionError answer"], "guard_doubt": ["Refused answer"],
    "guard_faults.is_a_time": ["Refused answer"], "guard_first": ["Refused raise"],
    "guard_in_form": ["UnicodeDecodeError answer", "Refused raise", "Refused raise", "Refused answer", "Exception answer"],
    "halt": ["(Refused, OSError) raise"], "instant_or_none": ["(ValueError, OverflowError) answer"],
    "interruptible.__enter__": ["BaseException raise"], "is_kind": ["(FileNotFoundError, NotADirectoryError) answer"],
    "items_gone": ["Refused answer"], "keep_doubt": ["(OSError, Refused) raise"], "keep_plan": ["(Refused, OSError) answer"],
    "latch_stop": ["(Refused, OSError) answer"], "latches": ["(Refused, OSError) answer"], "left_the_question": ["Refused answer"],
    "line_times": ["Refused answer"], "load_evidence_full": ["Refused raise", "Exception raise"], "look_patiently": ["Refused raise"],
    "lost_by_time": ["Refused answer"], "marks_of_two": ["FileNotFoundError answer", "OSError answer"],
    "may_be_named": ["freeze_plan.Refused answer"], "no_file_there": ["FileNotFoundError answer", "OSError answer"],
    "not_confirmed": ["OSError answer"], "nothing_by_hand": ["Refused raise", "(OSError, Refused) answer"],
    "open_run": ["Refused raise", "Refused raise"], "opened": ["OSError answer"], "own_end": ["Refused answer"],
    "own_run": ["Refused answer", "Refused answer"], "owners": ["Refused answer", "FileNotFoundError answer", "OSError answer"],
    "plan_of": ["Refused raise"], "railway_version": ["(Refused, UnicodeDecodeError) answer"],
    "read_doubt": ["Refused answer", "(Refused, KeyError, TypeError, AttributeError, ValueError) answer"],
    "read_fingerprint": ["(EOFError, UnicodeError) raise", "Refused raise", "(OSError, ValueError, AttributeError) raise"],
    "registry_check": ["Refused raise"], "registry_guard": ["OSError raise", "Refused raise"], "registry_is_sound": ["Refused raise"],
    "registry_locked": ["BlockingIOError raise"], "registry_state": ["Refused raise", "(Refused, OSError) answer"],
    "registry_told": ["Refused answer"], "rehearse": ["(Refused, freeze_plan.Refused) raise", "Exception raise"],
    "rehearse_at_freeze": ["Refused raise"], "repair_onetime": ["(Refused, OSError) raise"], "repoint_readiness": ["Refused raise"],
    "reserved_here": ["Refused answer"], "room_on_the_disk": ["OSError raise"],
    "run_dir": ["Refused raise", "OSError raise", "Refused raise", "OSError raise"],
    "run_tool": ["(OSError, ValueError, subprocess.SubprocessError) raise"],
    "run_writer_process": ["(ValueError, OSError) answer", "BaseException raise", "OSError answer", "OSError answer"], "said_it": ["Refused raise"],
    "same_file": ["OSError answer"], "saved_at": ["OSError raise"], "show": ["(OSError, ValueError) raise"],
    "shown_ids_of": ["(KeyError, TypeError, AttributeError, ValueError) answer"], "signals_trapped.__enter__": ["ValueError answer"],
    "sitting1_bound.__enter__": ["Refused raise", "Refused raise"],
    "sitting1_held.__enter__": ["Refused raise", "OSError raise", "Refused raise", "OSError raise", "Refused raise", "BaseException raise"],
    "state_is_here": ["Refused raise"], "state_read": ["OSError raise", "Refused raise"],
    "status": ["OSError answer", "Refused answer", "Refused answer", "Refused answer", "Refused answer", "OSError answer", "Refused raise", "(Refused, OSError) answer", "Refused answer", "Refused answer", "Refused answer", "Refused answer"],
    "status.latch_of": ["(Refused, OSError) answer"], "status.look": ["Refused answer"], "still_here": ["FileNotFoundError answer", "OSError raise"],
    "stop": ["Interrupted raise", "Refused raise", "Interrupted raise"], "stop_claims": ["(Refused, OSError, ValueError) answer"],
    "stop_without_the_records": ["Interrupted raise", "Refused raise"],
    "strict_json": ["UnicodeDecodeError raise", "Refused raise", "(ValueError, RecursionError, MemoryError) raise"],
    "supervisor_lines": ["Refused answer"], "too_late": ["Refused answer"], "trace_in": ["(Refused, RecursionError) answer"],
    "trigger_runs": ["Refused raise"], "typed_instant": ["Refused raise"], "unjudged": ["(OSError, Refused) answer"],
    "verify_close": ["Refused raise", "Exception raise"], "verify_pre": ["Refused raise", "Exception raise"], "whole_file": ["Refused raise"],
    "why_stopped": ["OSError answer", "Refused answer"], "write_doubt": ["OSError answer"], "write_stop": ["OSError answer"],
    "writer_state_check": ["OSError raise"], "writer_state_to_disk": ["OSError raise"], "writer_word": ["Refused answer", "Refused answer"],
    "wrote_it_all": ["Refused answer"]}


class Killed(BaseException):
    pass


class Claims(r18.Base):
    """Correction 3: the evidence belongs to this run and step before a record says so. A command that dies at any point leaves no
    record whose evidence another run or step could use, and the same command can always be given again."""

    @contextlib.contextmanager
    def dying(self, at):
        """The process dies at point `at` (key-store writes and reads, links, new files): nothing more is written after it."""
        n, dead = [0], []

        def point():
            n[0] += 1
            if n[0] == at:
                dead.append(1)
            if dead:
                raise Killed()

        def through(real):
            return lambda *a, **k: (point(), real(*a, **k))[1]
        opened = os.open

        def o(path, flags, *a, **k):
            if flags & os.O_CREAT and str(self.root) in str(path):
                point()
            return opened(path, flags, *a, **k)
        names = ("set_head", "set_registry", "get_registry", "get_head")
        with contextlib.suppress(Killed), patch.multiple(self.ks, **{k: through(getattr(self.ks, k)) for k in names}), \
                rs.disk(link=through(os.link), open=o, unlink=through(os.unlink)):
            yield n, dead

    def test_killed_at_every_point_of_a_close(self):
        prepare, act = self.commands()["close PASS"]
        at = 1
        while True:
            prepare()
            with self.dying(at) as (n, dead):
                act()
            if not dead:
                break
            passed = [json.loads(p.read_text())["status"] for p in sorted(self.run.glob("rec-*.json"))][-1] == "PASS"
            self.evidence_of_every_record_is_taken((at, passed))
            st = self.status()[1]
            if st["stopped"]:  # between the head and the record: uncertain, a stop (R4-Q6 a)
                self.assertTrue(st["chain"].startswith("UNCOMMITTED_TAIL:"), (at, st["chain"]))
            else:
                self.assertEqual(act(), "STEP_NOT_OPEN" if passed else None, at)
                self.assertEqual(self.status_of("backup-proof"), "PASS", at)
            at += 1
        self.assertGreater(at, 8)

    def evidence_of_every_record_is_taken(self, note):
        markers = {p.name: json.loads(p.read_text()) for p in (self.root / sr.REGISTRY_NAME).glob("[0-9a-f]*")}
        mine = json.loads((self.run / "manifest.json").read_text())["run_id"]
        for p in sorted(self.run.glob("rec-*.json")):
            r = json.loads(p.read_text())
            if (r["step"], r["status"]) == ("backup-proof", "PASS"):
                self.assertEqual((markers[r["evidence_sha256"]]["run_id"], markers[r["evidence_sha256"]]["step"]), (mine, "backup-proof"), note)

    def test_two_runs_with_the_same_evidence(self):
        """The first one closed, and the first one refused at the commit: it keeps the evidence, the other is told so, plainly."""
        prepare, _ = self.commands()["close PASS"]
        for p in (patch.object(sr, "ONE_TIME_STEPS", ()), patch.object(rs, "own_latches", lambda *a: None)):  # two whole sittings on one target
            p.start()
            self.addCleanup(p.stop)
        for first_fails in (False, True):
            prepare()
            a, b = self.run, self.root / ("run-" + uuid.uuid4().hex[:8])
            b.mkdir(mode=0o700)
            rs.chain_pass(b, self.plan, *STEPS[:STEPS.index("backup-proof")])
            rs.chain_begin(b, self.plan, "backup-proof")
            ev = rs.att("backup-proof")
            with patch.object(self.ks, "set_head", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")) if first_fails else contextlib.nullcontext():
                self.assertEqual(refused(self.close, "backup-proof", ev), "KEYSTORE_WRITE_FAILED" if first_fails else None)
            self.run = b
            self.assertEqual(refused(self.close, "backup-proof", ev), "EVIDENCE_ALREADY_USED")
            self.assertEqual((self.status()[1]["stopped"], self.status_of("backup-proof")), (False, "UNKNOWN"))
            self.run = a
            self.assertEqual(refused(self.close, "backup-proof", ev), None if first_fails else "STEP_NOT_OPEN")

    def test_a_claim_without_a_record_harms_nobody(self):
        """A run that ends between the claim and the record, and a step then closed with OTHER evidence: the claim is no damage to any
        later load, of this run or another, and the evidence it names stays refused for every other step and run."""
        prepare, act = self.commands()["close PASS"]
        prepare()
        ev = rs.att("backup-proof")
        with patch.object(self.ks, "set_head", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
            self.assertEqual(refused(self.close, "backup-proof", {**ev, "checked": list(reversed(ev["checked"]))}), "KEYSTORE_WRITE_FAILED")
        run = sr.open_run(self.run, self.plan)[0]
        loose = {i for i, m in sr.evidence_claims(self.ks).items() if m["step"] == "backup-proof"}
        self.assertEqual(len(loose), 1)
        for i in loose:
            self.assertEqual(refused(sr.evidence_unused, run, [i], "schedule-removal"), "EVIDENCE_ALREADY_USED")
            self.assertIn(i, sr.evidence_unused(run, [i], "backup-proof"))
        if sr.evidence_identity(ev) in loose:  # an order without meaning is no other evidence: then one word more
            ev = {**ev, "note": "x"}
        self.assertEqual(refused(act), None)
        st = self.status()[1]
        self.assertEqual((st["registry"], st["chain"], st["stopped"], self.status_of("backup-proof")), ("VALID", "VALID", False, "PASS"))
        self.assertIsNone(refused(self.call, "begin", "schedule-removal"))
        prepare()  # another run beside it: the registry reads as good
        self.assertEqual((self.status()[1]["registry"], self.status()[1]["stopped"]), ("VALID", False))

    def test_a_pass_of_an_older_runner_that_was_never_claimed(self):
        """Rounds 6 to 19 claimed after the commit. A run directory they left with a committed PASS and no claim: the next command
        completes the claim first; when another run has taken the evidence meanwhile, every command refuses (round 22: and nothing is stopped)."""
        prepare, act = self.commands()["close PASS"]
        for taken in (False, True):
            prepare()
            with patch.object(sr, "claim_held", lambda *a: None):
                self.assertIsNone(act())
            r = json.loads(sorted(self.run.glob("rec-*.json"))[-1].read_text())
            marker = self.root / sr.REGISTRY_NAME / r["evidence_sha256"]
            self.assertFalse(marker.exists())
            if taken:
                sr.claim_evidence(r["evidence_sha256"], "another-run", "backup-proof", self.ks)
            self.assertEqual(refused(self.call, "begin", "schedule-removal"), "EVIDENCE_REGISTRY_CONFLICT" if taken else None)
            self.assertEqual(self.status()[1]["stopped"], False)
            self.assertEqual(json.loads(marker.read_text())["run_id"], "another-run" if taken else r["run_id"])

    def test_a_revoke_that_could_not_be_written(self):
        """What test_lost_revoke_is_written_by_stop checked, where it can still happen: a STOP file lands with the record of the PASS and
        the disk is full from then on. The stop holds (marker or latch) when the file is gone, and `stop` finishes the records."""
        prepare, act = self.commands()["close PASS"]
        prepare()
        real, down = os.link, []

        def link(a, b, **k):
            if down:
                raise OSError(errno.ENOSPC, "x")
            data = Path(a).read_bytes()
            real(a, b, **k)
            if os.path.basename(b).startswith("rec-") and b'"status":"PASS"' in data:
                self.stop_file.touch()
                down.append(1)
        with rs.disk(link=link):
            self.assertIn("STOPPED", act())
        self.stop_file.unlink()
        self.assertEqual(self.status()[1]["stopped"], True)
        self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 0)
        self.assertEqual((self.status()[1]["chain"], self.status()[1]["stopped"]), ("VALID", True))


class Damage(r18.Base):
    """Round 22: a file or the registry that reads wrong refuses this command only; the next one looks again."""

    def reads(self, spoil):
        """`begin` on a run whose newest record is spoiled in the reads `spoil`: (refusal, times read, times asked, stopped)."""
        self.new_run("baseline")
        last, bad = str(sorted(self.run.glob("rec-*.json"))[-1]), self.root / "spoiled.json"
        bad.write_text("{")
        opened, head, n, asked = os.open, self.ks.get_head, [0], [0]

        def o(path, flags, *a, **k):
            if str(path) == last and not flags & os.O_CREAT:
                n[0] += 1
                path = str(bad) if n[0] in spoil else path
            return opened(path, flags, *a, **k)

        def get_head(r):
            asked[0] += 1
            return head(r)
        with rs.disk(open=o), patch.object(self.ks, "get_head", get_head):
            got = refused(self.call, "begin", "decisions")
        return got, n[0], asked[0], self.status()[1]["stopped"]

    def test_a_bad_read_ends_nothing(self):
        first = self.reads((1,))  # round 22: the first look asks each record only whether it proves a stop; one that cannot be read proves nothing
        self.assertEqual((first[0], first[3]), (None, False))
        good, once = self.reads(()), self.reads((2,))
        self.assertEqual((good[0], good[3], once[0], once[3]), (None, False, "RECORD_MALFORMED", False))
        self.assertIsNone(refused(self.call, "begin", "decisions"))

    def test_the_registry_too(self):
        for spoil, want in (((), None), ((1,), "EVIDENCE_REGISTRY_BROKEN")):
            self.new_run("baseline")
            real, get, asked, n = sr.registry_state, self.ks.get_registry, [], [0]

            def state(ks, real=real, n=n, spoil=spoil):
                n[0] += 1
                got = real(ks)
                sr.need(n[0] not in spoil, "EVIDENCE_REGISTRY_BROKEN")
                return got
            with patch.object(sr, "registry_state", state), patch.object(self.ks, "get_registry", lambda r, get=get, asked=asked: (asked.append(1), get(r))[1]):
                self.assertEqual(refused(self.call, "begin", "decisions"), want)
            self.assertEqual(self.status()[1]["stopped"], False)
            self.assertGreaterEqual(len(asked), 1)


class NoAnswer(r18.Base):
    """The rules this round changes: each shows what still cannot pass (NOTES-r20.md, one line each)."""

    def test_rule_1_a_registry_that_gives_no_answer_passes_nothing(self):
        prepare, act = self.commands()["close PASS"]
        prepare()
        with patch.object(self.ks, "get_registry", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
            self.assertEqual(act(), "KEYSTORE_READ_FAILED")
        self.assertEqual((self.status_of("backup-proof"), self.status()[1]["stopped"]), ("UNKNOWN", False))
        self.assertIsNone(act())
        shutil.rmtree(self.root / sr.REGISTRY_NAME)  # round 22: nor does an answer that shows the damage end the run
        self.assertEqual(refused(self.call, "begin", "schedule-removal"), "EVIDENCE_REGISTRY_MISSING")
        self.assertEqual((self.status()[1]["stopped"], self.status()[1]["stop_held_by"]), ("UNKNOWN", []))

    def test_a_clock_that_is_behind_is_named(self):
        self.new_run("baseline")
        run = sr.open_run(self.run, self.plan)[0]
        late = sr.dt.datetime.fromisoformat(run.chain[-1]["at"]) - sr.dt.timedelta(minutes=5)
        self.assertEqual(refused(sr.six_hour_rule, run, "closed-configuration", late), "CLOCK_IS_BEHIND_THE_LAST_RECORD:IF_THE_NETWORK_SAYS_THE_SAME_TIME_WAIT_AND_NEVER_SET_IT")

    def test_rule_6_another_device_number_is_no_other_directory(self):
        """rt-labyrinth device.py: status said VALID and every close refused for good after a restart. Path and inode bind, and the
        directory's anchor and the chain's head in the key store bind the contents; status and begin give the same answer."""
        real, own = os.stat, self.run.stat().st_ino

        def stat(dev, ino):
            def f(p, **k):
                s = real(p, **k)
                return s if s.st_ino != own else types.SimpleNamespace(st_dev=s.st_dev + dev, st_ino=s.st_ino + ino, st_mode=s.st_mode, st_uid=s.st_uid)
            return f
        self.new_run("baseline")
        own = self.run.stat().st_ino
        with patch.object(sr.os, "stat", stat(7, 0)):
            self.assertEqual((self.status()[1]["stopped"], refused(self.call, "begin", "decisions")), (False, None))
        self.new_run("baseline")
        way = "RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR"
        own = self.run.stat().st_ino
        with patch.object(sr.os, "stat", stat(0, 1)):
            self.assertIn(way, self.status()[1]["chain"])
            self.assertEqual(refused(self.call, "begin", "decisions"), way)
        self.assertEqual(self.status()[1]["stopped"], False)

    def test_a_refusal_that_comes_first_hides_no_leftover(self):
        """rt-inquisitor p8_hidden_stop.py: a mistyped plan path or a foreign file under deploy/gate5, and a crash leftover in the run."""
        for foreign in (False, True):
            for command, more in (("stop", ()), ("begin", ("new-resources",)), ("close", ("merge", "--result", "PASS"))):
                self.new_run("baseline", "decisions", "production-branch-repoint", begun="merge")
                left = self.run / (".new-" + "a" * 32)  # round 22: the head names it, and it did not land
                left.write_text("{")
                self.ks.set_head(json.loads((self.run / "manifest.json").read_text())["run_id"], "%d:%s:PASS" % (len(list(self.run.glob("rec-*.json"))) + 1, sr.sha(b"{")))
                with patch.object(sr, "code_manifest", side_effect=sr.Refused("CODE_UNLISTED:.DS_Store")) if foreign else contextlib.nullcontext():
                    got = refused(sr.main, [command, *more, "--run", str(self.run), "--plan", str(self.plan) + ("" if foreign else "x")])
                    self.assertEqual(got is None, command == "stop")  # round 22: a stop asks for no plan and no code
                left.unlink(missing_ok=True)
                self.assertEqual(self.status()[1]["stopped"], True, (foreign, command))

    def test_init_can_be_given_again(self):
        """The key store failing at each of its writes: nothing is bound before the directory's own anchor, the last of them."""
        for name in ("create_key", "set_head", "create_dir"):
            for landed in (False, True):
                self.new_run()
                real, n = getattr(self.ks, name), [0]

                def failing(*a, real=real, n=n, landed=landed):
                    n[0] += 1
                    if n[0] == 1:
                        if landed:
                            real(*a)
                        raise sr.Refused("KEYSTORE_WRITE_FAILED")
                    return real(*a)
                with self.subTest(name=name, landed=landed), patch.object(self.ks, name, failing):
                    first = refused(self.call, "init")
                    self.assertEqual(first, None if (name, landed) == ("create_dir", True) else "KEYSTORE_WRITE_FAILED")
                    if first:
                        self.assertIsNone(refused(self.call, "init"))
                    self.assertEqual((self.status()[1]["chain"], self.status()[1]["stopped"]), ("VALID", False))

    def test_a_disk_that_fails_at_the_last_link_of_init_names_the_way_out(self):
        self.new_run()
        with patch.object(sr.os, "link", side_effect=OSError(errno.ENOSPC, "x")):
            self.assertEqual(refused(self.call, "init"), "INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY:OSError")


class HeadAnswer(r18.Base):
    """A head whose write was refused or timed out: read back, and asked again when there is no answer."""

    def begin(self, landed, silent):
        """`begin` whose set_head raises (having written or not) and whose next `silent` reads of the head give no answer."""
        self.new_run("baseline")
        real_set, real_get, n = self.ks.set_head, self.ks.get_head, [None]

        def set_head(r, h):
            if landed:
                real_set(r, h)
            n[0] = silent
            raise sr.Refused("KEYSTORE_WRITE_FAILED")

        def get_head(r):
            if n[0]:
                n[0] -= 1
                raise sr.Refused("KEYSTORE_READ_FAILED")
            return real_get(r)
        waits = []
        with patch.object(self.ks, "set_head", set_head), patch.object(self.ks, "get_head", get_head), patch.object(
                sr, "retry_wait", lambda s: waits.append(s) or True), patch.object(sr.Run, "LOOK_AGAIN_SECONDS", (0.5, 1.0, 2.0)):
            got = refused(self.call, "begin", "decisions")
        return got, waits, self.status()[1]

    def test_with_and_without_an_answer(self):
        for landed, silent, waits, want in ((False, 0, [0.5, 1.0, 2.0], "KEYSTORE_WRITE_FAILED"), (False, 3, [0.5, 1.0, 2.0], "KEYSTORE_WRITE_FAILED")):
            got, waited, st = self.begin(landed, silent)
            self.assertEqual((got, waited, st["stopped"], self.status_of("decisions")), (want, waits, False, None))
            self.assertIsNone(refused(self.call, "begin", "decisions"))
        for silent in (0, 1, 3):  # it had landed: with an answer the command goes on to the end
            got, waited, st = self.begin(True, silent)
            self.assertEqual((got, len(waited), st["stopped"], self.status_of("decisions")), (None, 2 * silent, False, "PASS"))
        got, _, st = self.begin(True, 99)  # no answer in 3.5 s, and it had landed: the next load finds a head without its record (lost-run list)
        self.assertEqual((got, st["stopped"], st["chain"]), ("KEYSTORE_WRITE_FAILED", True, "UNCOMMITTED_TAIL:INTENT_WITHOUT_RECORD"))


class SmallTexts(r18.Base):
    """rt-mutagen, addendum 2: each text and each limit that a mutant could change unseen."""

    def test_what_stop_says_about_the_claims(self):
        for error, want in ((sr.Refused("KEYSTORE_WRITE_FAILED"), "NOT_WRITTEN:KEYSTORE_WRITE_FAILED"), (OSError(errno.EIO, "secret words"), "NOT_WRITTEN:OSError"), (None, "COMPLETE")):
            self.new_run("baseline", begun="decisions")
            self.stop_file.touch()
            out = io.StringIO()
            with contextlib.redirect_stdout(out), patch.object(sr, "repair_claims", side_effect=error):
                sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])
            self.assertIn('"evidence_claims": "%s"' % want, out.getvalue())

    def test_the_registry_line_of_status_is_cut_at_100(self):
        self.new_run("baseline")
        with patch.object(sr, "registry_check", side_effect=sr.Refused("x" * 101)):
            self.assertEqual(self.status()[1]["registry"], "UNREADABLE:" + "x" * 30 + "...[CUT:21]..." + "x" * 50)

    def test_a_decision_id_in_a_refusal_is_quoted_whole(self):
        row = {"id": "D16-" + "a" * 40, "status": "RESOLVED", "blocks": [], "admission_changes": []}
        self.assertEqual(refused(fp.check_decisions, {"decisions": [row]}), "DECISIONS_ADMISSION_CHANGES:\"D16-" + "a" * 40 + "\":NOT_OUR_WORDS")

    def test_a_name_of_128_characters_can_be_named_in_a_decision(self):
        """rt: names of 102 to 128 characters are names of variables; a decision could not name one."""
        for n, ok in ((101, True), (102, True), (128, True), (129, False)):
            row = {"id": "D16-a", "status": "RESOLVED", "blocks": [], "resolution": "yes",
                   "admission_changes": [{"service": "seo", "field": "names-extra:" + "A" * n, "value": "present"}]}
            self.assertEqual(refused(fp.check_decisions, {"decisions": [row]}), None if ok else "DECISIONS_ADMISSION_CHANGES:\"D16-a\":NOT_OUR_WORDS")
            self.assertEqual(fp.VARIABLE_NAME.fullmatch("A" * n) is not None, ok)

    def test_the_capacity_report_reads_strict_json_only(self):
        for text in ('{"a": 1, "a": 2}', '{"a": NaN}', '{"a": Infinity}'):
            with self.subTest(text), self.assertRaises(ValueError):
                sr.capacity_report.strict(text)
        self.assertEqual(sr.capacity_report.strict('{"a": [1]}'), {"a": [1]})


def first_of(pairs):
    return [k for k, _ in pairs]


class GuardText(r13.LiveBase):
    """Correction 1: a byte-order mark is text; bytes that are no text in any encoding end the run (Andre, round 6)."""

    def begin(self, data):
        self.fresh_run()
        self.history(*STEPS[:STEPS.index("secret-commit")])
        f = self.root / "guard.json"
        f.write_bytes(data)
        with NOBLOCK():
            return refused(sr.main, ["begin", "secret-commit", "--run", str(self.run), "--plan", str(self.plan), "--evidence", str(f)]), sr.status(self.run)["stopped"]

    @rs.types_the_phrase()
    def test_each_kind_of_file(self):
        """On the lost-run list: the guard's fatal facts, once a person typed them (round 25). Not on it: a wrong shape, damage, or bytes that are no text."""
        good = json.dumps(T.guard()).encode()
        fatal, bom = good.replace(b'"railway_config_apply_used": false', b'"railway_config_apply_used": true'), b"\xef\xbb\xbf"
        self.assertNotEqual(good, fatal)
        for name, data, want in (
                ("a mark and a fatal fact", bom + fatal, ("EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE", False)),
                ("a fatal fact", fatal, ("RAILWAY_CONFIG_APPLY_USED", True)),
                ("no text", b"\xff\xfe\xfd" + b"\x80" * 20, ("EVIDENCE_NOT_UTF8", False)),
                ("cut off, one of its own keys", b'{"compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "config.load"', ("EVIDENCE_MALFORMED", False)),
                ("cut off, and a fact in it", b'{"compliance_deployments": [{"deployment_status": "SUCCESS", "stopped_at": "past config.load"', ("EVIDENCE_MALFORMED", False)),
                ("a wrong shape", json.dumps({**T.guard(), "note": 1}).encode(), ("GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN", False)),
                ("cut off before any of its own", b'{"captured_at": "2026-12-2', ("EVIDENCE_MALFORMED", False)),
                ("words of a guard, no key", b'{"note": "railway_config_apply_used was read', ("EVIDENCE_MALFORMED", False))):
            with self.subTest(name):
                self.assertEqual(self.begin(data), want)
        self.assertEqual(self.begin(bom + good), ("EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE", False))
        self.assertEqual(self.begin(bom + b'{"a": 1}'), ("EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE", False))

    def test_quoted_keys(self):
        for text, keys in (('{"a": 1, "b" : [2', ["a", "b"]), ("{'a': \"b: c\", 'd':", ["a", "d"]), ('"a\\u0062": 1', ["ab"]), ('"a" "b": 1', ["b"]),
                           ('"x: y', []), ("a: 1", []), ("", []), ('"' * 50001, [])):
            began = time.monotonic()
            self.assertEqual(first_of(sr.paired_keys(text)), keys, text[:40])
            self.assertLess(time.monotonic() - began, 1)


class AdmissionLooks(r11.Admission):
    """rt-splitsecond p16 and the rule about a sitting 1 that is not there."""

    def test_a_stop_of_sitting_1_that_lands_with_the_record(self):
        for begins in (True, False):
            with self.subTest(begin=begins):
                if not begins:
                    rs.restart(self)
                self.bound(upto="capacity")
                if not begins:
                    with NOBLOCK():
                        self.adm(self.d, self.adm_plan, "begin", "capacity")
                real, out = self.ks.set_head, io.StringIO()

                def set_head(r, h, word=":UNKNOWN" if begins else ":PASS", real=real):
                    if h.endswith(word):
                        (self.run / "STOP").touch()
                    real(r, h)
                ev = {"measured_at": rs.captured_at(), "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}}
                argv = ["begin", "capacity"] if begins else ["close", "capacity", "--result", "PASS", "--evidence", self.ev(ev)]
                with patch.object(self.ks, "set_head", set_head), contextlib.redirect_stdout(out), NOBLOCK():
                    got = refused(self.adm, self.d, self.adm_plan, *argv)
                self.assertEqual(got, "SITTING1_STOPPED")
                self.assertNotIn("perform actions", out.getvalue())
                self.assertNotIn('"status": "PASS"', out.getvalue())
                self.assertEqual((sr.status(self.d)["stopped"], sr.record(self.d, "capacity")["status"]), (True, "FAIL"))

    def test_rule_5_a_sitting_1_that_is_not_there(self):
        """Gone (a disk that is not mounted) is no answer: refused, and good again when it is back. So is a changed one (round 22)."""
        self.bound(upto="capacity")
        away = self.run.with_name("away")
        self.run.rename(away)
        with NOBLOCK():
            self.assertRegex(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"), "^SITTING1_NOT_FOUND:")
        self.assertIsNone(sr.record(self.d, "capacity"))
        away.rename(self.run)
        self.assertEqual(sr.status(self.d)["stopped"], False)
        with NOBLOCK():
            self.assertIsNone(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"))
            last = sorted(self.run.glob("rec-*.json"))[-1]
            last.write_bytes(last.read_bytes().replace(b'"PASS"', b'"FAIL"'))
            self.assertRegex(refused(self.adm, self.d, self.adm_plan, "close", "capacity", "--result", "PASS", "--evidence", self.ev({})), "^SITTING1_")
            self.assertEqual(sr.status(self.d)["stopped"], "UNKNOWN")
            last.write_bytes(last.read_bytes().replace(b'"FAIL"', b'"PASS"'))
        self.assertEqual(sr.status(self.d)["stopped"], False)


class WriterByHand(unittest.TestCase):
    """rt-usurper p2_direct_writer.py: `provision_operator.py --apply` typed by hand wrote with no run, no order and no one-time latch."""
    ARGS = ["--apply", "--binding", "b", "--binding-sha256", "0" * 64, "--state", "s", "--confirm-exclusive-sitting", "--confirm-production-branch-pinned",
            "--confirm-manual-sealing", "--confirm-presence-manifest-current"]

    def test_only_the_runners_two_pipes_start_it(self):
        r, w = os.pipe()
        f = os.open(os.devnull, os.O_RDWR)
        for fd in (r, w, f):
            self.addCleanup(os.close, fd)

        def read(path):
            raise po.Refused("READ")
        with patch.object(po, "read_binding", read), patch.object(po, "CLI", lambda b: self.fail("a call of the CLI")), patch.object(
                po.resource, "setrlimit"), patch.object(po.os, "umask"):
            for more in ([], ["--ready-fd", str(w)], ["--go-fd", str(r)], ["--ready-fd", str(w), "--go-fd", str(f)], ["--ready-fd", str(w), "--go-fd", "987"]):
                with self.assertRaisesRegex(po.Refused, "^WRITER_IS_STARTED_BY_THE_SITTING_RUNNER_ONLY$"):
                    po.main(self.ARGS + more)
            with self.assertRaisesRegex(po.Refused, "^READ$"):
                po.main(self.ARGS + ["--ready-fd", str(w), "--go-fd", str(r)])

    def test_nothing_else_starts_the_direct_form(self):
        for f in ("provision_operator.py", "sitting_runner.py", "writer_binding.py"):
            for n in ast.walk(ast.parse((GATE5 / f).read_text())):
                self.assertFalse(isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "execute", f)


class RecordLimits(r13.LiveBase):
    """rt-siphon siphon_record.py: a record over its size limit was refused at the last step only. The rehearsal builds each record's bytes."""

    def test_the_rehearsal_applies_the_limit_of_every_record(self):
        with rs.before_the_merge():
            chain = sr.rehearse(self.frozen, git=sr.PlannedMerge(rs.reviewed_head())).chain
            sizes = {(r["step"], r["status"]): len(sr.canonical(r)) for r in chain}
            self.assertEqual(max(sizes, key=sizes.get), ("capacity", "PASS"))
            self.assertLess(max(sizes.values()), 1_000_000)
            with patch.object(sr, "RECORD_LIMIT", max(sizes.values()) - 1000):
                got = refused(sr.rehearse, self.frozen, git=sr.PlannedMerge(rs.reviewed_head()))
        self.assertEqual(got, "NOT_READY:capacity:RECORD_TOO_LARGE")


if __name__ == "__main__":
    unittest.main()
