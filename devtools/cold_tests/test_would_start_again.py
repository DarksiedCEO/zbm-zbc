"""R40-BLA-1. The Ledger goes away in the middle of ONE write of Finance, Legal or Compliance, or SEO is killed in one: the application works on, but it would never start again, and a nightly backup, a release and a
reopening all start it again. It is asked while all are open, nobody is shut for it, a person hears which list is to be approved, and one deployment with its name heals it. With the real applications."""
import contextlib
import hashlib
import http.client
import http.server
import io
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import advice
import cold_shutdown
import condition
import coordinator
import coordinator_repair
import log_reconcile
import older_volumes
import owner
import five_owners
import owner_rearm
import owner_wire
import real_business
import repair_cli
import schedule_state
import self_open
import test_real_applications as real
from owner_wire import Refused, canonical, decode
from supervisor_log import word

setUpModule = real.setUpModule
VARIABLE = {m: v for m, (_, v) in log_reconcile.ROUTE.items()}


_NOWHERE = tempfile.TemporaryDirectory()  # an empty control folder: no restore has filled it
NOWHERE = Path(_NOWHERE.name)


class Writes:
    """One ordinary write of each: what comes before it is done here, and the write itself is given back. It says what the caller hears."""

    def __init__(self, r):
        self.r, self.n = r, 0

    def legal(self):
        """The founder approves the order form of a next client."""
        r, t = self.r, self.r.tokens["legal"]
        self.n += 1
        head = {"Authorization": "Bearer " + t["service"], "X-Andre-Approval-Token": t["andre"], "Content-Type": "application/json"}

        def post(path, **body):
            status, raw = r.route("legal", "POST", "/legal/v1/documents/sow_seo_audit/versions" + path, head, json.dumps({"request_id": "next-%d%s" % (self.n, path[-8:].strip("/")), **body}))
            return status, json.loads(raw)
        v = post("", entity="zbm", party_ref="client:acme-%d" % (self.n + 10), variables={"client_legal_name": "Beta LLC", "fee_usd": "1200.00"})[1]
        return lambda: post("/%s/founder-approval" % v["version"], version_sha256=v["sha256"], rationale="Founder approval (ADR 0022): the documents of ZBM as approved by me as founder.", founder_confirms=True)[0]

    def compliance(self):
        """A client does business from another country than it said."""
        self.n += 1
        country = ("CA", "MX", "BR", "FR", "DE", "IT", "ES", "PT", "NL", "BE", "SE", "NO")[self.n - 1]

        def write():
            try:
                self.r.ask("compliance", "refuses", self.r.clients[0].client, country)
                return 200
            except real_business.No:
                return 503
        return write

    def finance(self):
        """A part of the money is given back."""
        self.n += 1
        events = self.r.ask("stripe", "refunds", self.r.clients[0].payment, 1000 * self.n)
        return lambda: max(self.r.deliver(e) or 0 for e in events)


def away(r, write, after):
    r.ask("ledger", "goes_away", after)
    try:
        return write()
    finally:
        r.ask("ledger", "goes_away", None)


class TheQuestion(unittest.TestCase):
    """At each write of the Ledger that one ordinary step makes: what is said while it works is what happens at the next start."""

    def supervisor(self, r, member):
        t = r.tokens[member]
        head = {"Authorization": "Bearer " + t["service"]}

        def req(path, headers, seconds):
            status, raw = r.route(member, "GET", path, headers)
            return status, json.loads(raw)

        def ledger_answers(seconds):
            with contextlib.suppress(OSError, http.client.HTTPException):
                return r.route("ledger", "GET", "/ledger/entries", {"Authorization": "Bearer " + "l" * 40})[0] == 200
            return False
        return NS(member=member, boot="b", ledger_answers=ledger_answers, headers=lambda: dict(head), root=NOWHERE, journal=NS(doc={}), env={{"finance": "FIN", "legal": "LEGAL", "compliance": "COMPLIANCE"}[member] + "_ANDRE_APPROVAL_TOKEN": t["andre"]}, req=req, would_void=None)

    def test_it_says_what_happens(self):
        met = {}
        with patch.object(log_reconcile, "say", lambda *a, **k: None):
            for member in log_reconcile.ROUTE:
                for after in range(12):
                    with self.subTest(member, after=after), tempfile.TemporaryDirectory() as base:
                        r = real_business.Business(base)
                        self.addCleanup(r.end)
                        r.everybody()
                        r.begin()
                        r.pays()
                        o = self.supervisor(r, member)
                        self.assertIsNone(log_reconcile.starts_again(o, 9))
                        r.ask("ledger", "goes_away", 0)
                        self.assertEqual(log_reconcile.starts_again(o, 9)[0], log_reconcile.SILENT)  # an outage is no word about the store
                        r.ask("ledger", "goes_away", None)
                        heard = away(r, getattr(Writes(r), member)(), after)
                        says = log_reconcile.starts_again(o, 9)
                        r.end(member, clean=True)
                        try:
                            r.start(member)
                            starts = True
                        except real_business.No as exc:
                            self.assertIn("refusing to start", str(exc))
                            starts = False
                        self.assertEqual(says is None, starts, (says, heard))
                        if says is not None:
                            self.assertEqual((says[0], len(says[1]), says[2] > 0), (log_reconcile.AGAIN, 16, True))
                            met[member] = met.get(member, 0) + 1
                        r.end()
                        if heard == 200 and member != "compliance":  # this one goes on without a word to its caller
                            break
        self.assertEqual({m for m, n in met.items() if n}, set(log_reconcile.ROUTE), met)


class OnlyThisList(unittest.TestCase):
    """Andre's word of 2026-12-28: his token declares void only the list whose name he has set, if it is the list just shown."""

    def settles(self, r, member, name, sent):
        t, said = r.tokens[member], []

        def launch(initial, **more):
            r.end(member, clean=True)
            r.start(member, **more)

        def send(path, head, body):
            sent.append((path, head["X-Andre-Approval-Token"] == t["andre"], body["void_event_ids"]))
            status, raw = r.route(member, "POST", path, {**head, "Content-Type": "application/json"}, json.dumps(body))
            return status, json.loads(raw)
        o = TheQuestion.supervisor(self, r, member)
        o.launch, o.stop_for_good, o.reconcile = launch, lambda: None, name
        with patch.object(log_reconcile, "say", lambda who, **facts: said.append((facts["reason"], facts["approve"]))):
            try:
                log_reconcile.settle(o, send)
            except Refused as exc:
                return str(exc), said
        return None, said

    def test_the_token_voids_only_the_list_that_was_named(self):
        for member in log_reconcile.ROUTE:
            with self.subTest(member), tempfile.TemporaryDirectory() as base:
                r = real_business.Business(base)
                self.addCleanup(r.end)
                r.everybody()
                r.begin()
                r.pays()
                writes, o, names = Writes(r), TheQuestion.supervisor(self, r, member), []
                with patch.object(log_reconcile, "say", lambda *a, **k: None):
                    for _ in range(12):  # twice something is left behind: the list that was named first is no longer the list
                        for after in (1, 2, 3):
                            away(r, getattr(writes, member)(), after)
                            again = log_reconcile.starts_again(o, 9)
                            if again and again[1] not in names:
                                names.append(again[1])
                                break
                        if len(names) > 1:
                            break
                old, now = names[0], names[-1]
                self.assertNotEqual(old, now)
                sent = []
                for name in ("1", old, now[:-1], now.upper() + "x", "0" * 16):
                    self.assertEqual(self.settles(r, member, name, sent), (log_reconcile.WAITS, [("WOULD_VOID", now)]), name)
                self.assertEqual(sent, [])
                self.assertEqual(self.settles(r, member, now, sent), (None, [("HAS_VOIDED", now)]))
                self.assertEqual([(path, token) for path, token, _ in sent], [(log_reconcile.ROUTE[member][0], True)])
                self.assertEqual(self.settles(r, member, now, sent), (None, []))  # the variable was left there: nothing is sent once more
                self.assertEqual(len(sent), 1)

    def test_forty_at_once_and_a_lost_answer(self):
        """The same deed from forty sides, as after an answer that nobody heard: one line in the books of each service, and all hear the same."""
        for member in log_reconcile.ROUTE:
            with self.subTest(member), tempfile.TemporaryDirectory() as base:
                r = real_business.Business(base)
                self.addCleanup(r.end)
                r.everybody()
                r.begin()
                r.pays()
                o, writes = TheQuestion.supervisor(self, r, member), Writes(r)
                with patch.object(log_reconcile, "say", lambda *a, **k: None):
                    for after in range(12):
                        away(r, getattr(writes, member)(), after)
                        if log_reconcile.starts_again(o, 9):
                            break
                r.end(member, clean=True)
                r.start(member, **{VARIABLE[member]: "1"})
                name, this = log_reconcile.plan(o, 9)
                body = json.dumps({"request_id": "supervisor-reconcile-" + name, **this})
                before, heard = len(r.ask("ledger", "entered")), []

                def one(r=r, member=member, o=o, body=body, heard=heard):
                    while True:
                        try:
                            status, raw = r.route(member, "POST", log_reconcile.ROUTE[member][0], {**log_reconcile.headers(o), "Content-Type": "application/json"}, body)
                            break
                        except OSError:  # forty at the same door of the harness: it is asked again, as after a lost answer
                            time.sleep(.1)
                    heard.append((status, json.loads(raw).get("reconcile_event_id")))
                racers = [threading.Thread(target=one) for _ in range(40)]
                for t in racers:
                    t.start()
                for t in racers:
                    t.join()
                done = {name for status, name in heard if status == 200}
                self.assertEqual((len(heard), len(done), {status for status, _ in heard} - {200, 409}), (40, 1, set()), set(heard))  # 409: Legal does not say it a second time
                voided = [e for e in r.ask("ledger", "entered")[before:] if e.get("event_id") in done]
                self.assertEqual(len(voided), 1)
                self.assertIsNone(log_reconcile.plan(o, 9))

    def test_a_list_longer_than_one_write_says_ask_first(self):
        """The volume may be older than the Ledger, and then real work is on the list. Its name says so, in the log and in the mail, and the name without it approves nothing."""
        lines, sent = [], []
        o = NS(member="finance", boot="b", root=NOWHERE, journal=NS(doc={}), headers=dict, env={}, would_void=None, launch=lambda *a, **k: None, stop_for_good=lambda: None,
               req=lambda *a: (200, {"fatal": [], "epoch": "e", "head_sha256": "h", "voidable": {"lines": lines, "event_ids": ["a", "b"]}}))
        for some, first in (([], ""), (["1"], ""), (["1", "2"], "ask-first-"), (["1", "2", "3"], "ask-first-")):
            lines[:] = some
            name = log_reconcile.plan(o, 1)[0]
            self.assertRegex(name, "^" + first + "[0-9a-f]{16}$")
        o.reconcile = name.removeprefix("ask-first-")
        with patch.object(log_reconcile, "say", lambda *a, **k: None), self.assertRaisesRegex(Refused, log_reconcile.WAITS):
            log_reconcile.settle(o, lambda *a: sent.append(a))
        self.assertEqual(sent, [])
        for what, wants, never in ((name, "speaks for a volume that was put back", "FIN_RECONCILE_MODE"), (o.reconcile, "If no: FIN_RECONCILE_MODE set to " + o.reconcile + " voids exactly the 2 events", "speaks for")):
            told, notice = [], {"word": "WOULD_NOT_START_AGAIN", "member": "finance", "what": what, "used": 2, "limit": 0}
            schedule_state.notices([notice])
            schedule_state.Schedule.notice(lambda key, epoch, error, *lines, told=told, **k: told.extend(lines), "x", {**notice, "since": 1})
            self.assertIn(wants, told[-1])
            self.assertNotIn(never, told[-1])
            self.assertTrue(told[-1].startswith("what to do: was a volume of finance put back"), told[-1])

    def test_a_volume_that_is_older_than_the_last_look_is_known(self):
        """Item 13. How far a service has come is kept at the coordinator, on another volume. Real files; each way in which a log can be another one."""
        with tempfile.TemporaryDirectory() as d:
            root, clock = Path(d), [100.0]
            log, known = root / "legal_log.jsonl", {}
            o = NS(member="legal", boot="b", source=root, root=NOWHERE, journal=NS(doc={}), phase="OPEN", ask_coordinator=lambda q: {"log_end": known.get(q["member"])})
            said = []
            self.enterContext(patch.object(log_reconcile, "say", lambda who, **f: said.append(f)))
            self.enterContext(patch.object(log_reconcile, "time", NS(monotonic=lambda: clock[0])))

            def look():
                clock[0] += 5
                known["legal"] = log_reconcile.log_end(o) or known.get("legal")
                return known["legal"]

            def is_older():
                return log_reconcile.older(o)
            self.assertEqual((look(), is_older()), (None, None))  # nobody knows
            lines = [b'{"n": %d, "x": "%s"}\n' % (n, b"y" * size) for n, size in enumerate((10, 20000, 10, 300000, 5))]
            for n in range(1, 6):
                log.write_bytes(b"".join(lines[:n]))
                look()
                self.assertEqual(look(), [sum(map(len, lines[:n])), hashlib.sha256(lines[n - 1]).hexdigest(), n])
            self.assertFalse(is_older())
            log.write_bytes(b"".join(lines) + b'{"cut')
            look(), look()
            self.assertFalse(is_older())
            log.write_bytes(b"".join(lines) + b"{}\n")  # one look has seen it, and the service cuts it off again
            seen = dict(known)
            look()
            self.assertEqual(known, seen)
            log.write_bytes(b"".join(lines))
            look()
            self.assertEqual((known, is_older()), (seen, False))
            for other in (b"".join(lines[:4]), b"".join(lines[:4]) + b"{}\n", b"".join(lines[:4]) + lines[4].replace(b"4", b"5"), b"", None):
                log.write_bytes(other) if other is not None else log.unlink()
                self.assertTrue(is_older(), other and other[-20:])
            self.assertEqual(said[-1]["first"], advice.OLDER % {"who": "legal"})
            for silent in (lambda q: {}, lambda q: (_ for _ in ()).throw(Refused("away"))):  # what it cannot know does not stop it
                for named in ("", "1", "a" * 16):  # nothing is started, and nothing declared void
                    o.ask_coordinator, o.reconcile = silent, named
                    with self.assertRaisesRegex(Refused, "does not say how far"):
                        is_older()
                self.assertEqual(said[-1]["reason"], "NOBODY_SAYS_WHETHER_ITS_VOLUME_IS_OLDER")
            for member in ("seo", "ledger"):
                self.assertIsNone(log_reconcile.older(NS(member=member)))
            o.phase = "CLOSED"
            self.assertIsNone(log_reconcile.log_end(o))

    def test_the_coordinator_keeps_how_far_they_had_come(self):
        """Of all five, the Ledger too (item 43); with the number of lines and the time at which that was first seen."""
        a, b = "a" * 64, "b" * 64
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            condition.remember(root, {"legal": {"phase": "OPEN", "log_end": [5, a, 1]}, "finance": {"phase": "CLOSED", "log_end": [1, a, 1]}, "ledger": {"phase": "OPEN", "log_end": [2, a, 1]}, "compliance": {"phase": "OPEN"}}, 100)
            self.assertEqual(condition.log_ends(root), {"legal": [5, a, 1, 100], "ledger": [2, a, 1, 100]})
            condition.remember(root, {"legal": {"phase": "OPEN", "log_end": [5, a, 1]}, "ledger": {"phase": "OPEN", "log_end": [7, b, 2]}}, 200)
            self.assertEqual(condition.log_ends(root), {"legal": [5, a, 1, 100], "ledger": [7, b, 2, 200]})
            c = NS(root=root)
            self.assertEqual([coordinator.Coordinator.catalog_status(c, "/status", {"kind": "log-end", "member": m})["log_end"] for m in ("legal", "finance")], [[5, a, 1, 100], None])
            for raw in (b"{", b"[]", b'{"legal":7}', b'{"legal":["7","x",1,1]}', b'{"legal":[7,8,1,1]}', canonical({"legal": [0, a, 1, 1]}), canonical({"legal": [5, a]}), canonical({"legal": [5, a, "1", 1]}), b'{"legal":null,"nobody":[]}'):  # also a valid form with wrong contents (item 35)
                (root / condition.LOG_ENDS).write_bytes(raw)
                (root / condition.SECOND).write_bytes(raw)
                self.assertEqual(condition.ends(root), ({}, list(owner_wire.MEMBERS)))
                self.assertEqual(condition.torn(root), [])  # it is not one of two

    def test_the_memory_is_kept_twice(self):
        """Item 58, 2. Whatever one of the copies is, the other one counts; if both can be read, per service the one that is further. Nobody writes over a bad one before all that is known was seen open."""
        a, b = "a" * 64, "b" * 64
        old, new = {"legal": [5, a, 1, 1], "seo": [9, a, 1, 1]}, {"legal": [7, b, 2, 2], "seo": [8, b, 1, 2]}

        def states(**ends):
            return {m: {"phase": "OPEN", "log_end": x} for m, x in ends.items()}
        for bad, good in ((condition.LOG_ENDS, condition.SECOND), (condition.SECOND, condition.LOG_ENDS)):
            for sick in (b"", canonical(old)[:20], b"{}", canonical({**old, "seo": [0, a, 1, 1]}), canonical({**old, "nobody": [1, a, 1, 1]}), "a folder", "a link", "an error", None):
                with self.subTest(bad, sick=sick), tempfile.TemporaryDirectory() as d:
                    root = Path(d)
                    (root / good).write_bytes(canonical(new))
                    if sick == "a folder":
                        (root / bad).mkdir()
                    elif sick == "a link":
                        (root / bad).symlink_to(root / good)
                    elif sick is not None:
                        (root / bad).write_bytes(canonical(old) if sick == "an error" else sick)
                    real = condition.twice.read

                    def read(path, sick=sick, bad=bad):
                        if sick == "an error" and Path(path).name == bad:
                            raise OSError("no")
                        return real(path)
                    with patch.object(condition.twice, "read", read):
                        self.assertEqual((condition.ends(root), condition.torn(root)), ((new, []), [bad] if sick is not None else []))
                        if sick == "a folder":
                            continue  # it cannot be put aside: the look says that it fails, and the good one counts
                        self.assertEqual(condition.remember(root, states(legal=[8, a, 3]), 3), [])  # SEO is not seen
                        kept = {**new, "legal": [8, a, 3, 3]}
                        self.assertEqual((condition.ends(root), condition.torn(root)), ((kept, []), [bad] if sick is not None else []))
                        self.assertEqual(condition.remember(root, states(legal=[8, a, 3], seo=[6, a, 1]), 4), ["seo"])  # nor does it hold what was seen
                        self.assertEqual(condition.torn(root), [bad] if sick is not None else [])
                        self.assertEqual(condition.remember(root, states(legal=[8, a, 3], seo=[8, b, 1]), 5), [])
                    self.assertEqual([decode((root / n).read_bytes()) for n in (bad, good)], [kept] * 2)
        with tempfile.TemporaryDirectory() as d:  # both good: the one that is further, for each
            root = Path(d)
            for name, v in ((condition.LOG_ENDS, old), (condition.SECOND, new)):
                (root / name).write_bytes(canonical(v))
            self.assertEqual(condition.ends(root), ({"legal": new["legal"], "seo": old["seo"]}, []))
            # killed between the two writes, and before the first of them
            for after in (1, 0):
                real, done = condition.twice.save, []

                def save(path, value, after=after):
                    if len(done) == after:
                        raise KeyboardInterrupt
                    done.append(path.name)
                    real(path, value)
                before = condition.log_ends(root)
                with patch.object(condition.twice, "save", save), self.assertRaises(KeyboardInterrupt):
                    condition.remember(root, states(legal=[20 - after, a, 9]), 9)
                self.assertEqual((done, condition.log_ends(root)["legal"][0], condition.torn(root)), ([condition.LOG_ENDS][:after], 19 if after else before["legal"][0], []))
            (root / condition.LOG_ENDS).unlink()
            (root / condition.SECOND).write_bytes(b"")  # one is away and the other one bad: nobody knows, and that is not "never seen"
            self.assertEqual(condition.ends(root), ({}, list(owner_wire.MEMBERS)))
            (root / condition.SECOND).unlink()
            self.assertEqual(condition.ends(root), ({}, []))
            # both bad: written anew only when all five are seen
            for name in (condition.LOG_ENDS, condition.SECOND):
                (root / name).write_bytes(b"")
            four = {m: [3, a, 1] for m in owner_wire.MEMBERS[:4]}
            condition.remember(root, states(**four), 1)
            self.assertEqual(condition.ends(root), ({}, list(owner_wire.MEMBERS)))
            condition.remember(root, states(**four, **{owner_wire.MEMBERS[4]: [3, a, 1]}), 1)
            self.assertEqual((condition.ends(root)[1], len(condition.log_ends(root)), condition.torn(root)), ([], 5, []))

    def test_an_older_volume_starts_nothing_and_voids_nothing(self):
        o = object.__new__(owner.Owner)
        o.member, o.reconcile, done = "legal", "a" * 16, []
        o.launch = lambda *a, **k: done.append("launched")
        with patch.object(log_reconcile, "settle", lambda o: done.append("settled")):
            for name in ("", "1", "a" * 16):
                o.reconcile = name
                with patch.object(log_reconcile, "older", lambda o: True), self.assertRaisesRegex(Refused, log_reconcile.OLDER):
                    o.start()
            self.assertEqual(done, [])
            with patch.object(log_reconcile, "older", lambda o: None):
                o.start()
        self.assertEqual(done, ["settled", "launched"])

    def test_it_changes_between_the_look_and_the_deed(self):
        lists = [["a"], ["a", "b"]]
        said, sent = [], []

        def req(*a):
            return 200, {"fatal": [], "epoch": "e", "head_sha256": "h", "voidable": {"lines": [], "event_ids": lists[min(len(sent), 1)]}}
        o = NS(member="legal", boot="b", root=NOWHERE, journal=NS(doc={}), headers=dict, env={}, req=req, would_void=None, launch=lambda *a, **k: None, stop_for_good=lambda: self.fail("it goes on"))
        first = log_reconcile.plan(o, 1)[0]
        o.reconcile = first
        with patch.object(log_reconcile, "say", lambda who, **facts: said.append((facts["reason"], facts["names"]))), self.assertRaisesRegex(Refused, log_reconcile.WAITS):
            log_reconcile.settle(o, lambda *a: sent.append(a) or (409, {}))
        self.assertEqual((said, len(sent), o.would_void != first), ([("WOULD_VOID", ["a", "b"])], 1, True))
        # it was done before, and that answer was lost: nothing is left, and the service goes on to its ordinary start
        lists[1], ended = [], []
        sent.clear()
        o.stop_for_good = lambda: ended.append(1)
        with patch.object(log_reconcile, "say", lambda *a, **k: None):
            log_reconcile.settle(o, lambda *a: sent.append(a) or (409, {}))
        self.assertEqual((ended, len(sent)), ([1], 1))


class TheLedgerHangs(unittest.TestCase):
    """R41-BLA-3: the service would read the Ledger under its own lock and answer nobody meanwhile. So the Ledger is asked first, by the same way and with a short time."""

    def test_the_service_is_not_asked_then(self):
        asked = []
        o = NS(member="finance", headers=dict, env={}, ledger_answers=lambda seconds: False, req=lambda *a: asked.append(a))
        self.assertEqual((log_reconcile.starts_again(o)[0], asked), (log_reconcile.SILENT, []))

    def test_the_real_question(self):
        how = {}

        class Relay(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                how["seen"] = (self.path, self.headers["Authorization"])
                if how["way"] == "hangs":
                    time.sleep(1.2)
                    return
                self.send_response(503 if how["way"] == "refuses" else 200)
                self.send_header("Content-Length", "20")
                self.end_headers()
                for _ in range(20):
                    with contextlib.suppress(OSError):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                    if how["way"] == "trickles":
                        time.sleep(.1)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Relay)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        real_connection = http.client.HTTPConnection
        with patch("owner.http.client.HTTPConnection", lambda host, port, timeout: real_connection(host, server.server_port if port == 27110 else 1, timeout=timeout)):
            for way, says in (("answers", True), ("refuses", False), ("hangs", False), ("trickles", False)):
                how["way"], began = way, time.monotonic()
                self.assertEqual(owner.Owner.ledger_answers(NS(env={"LEDGER_SERVICE_TOKEN": "t"}), .5), says, way)
                self.assertLess(time.monotonic() - began, 1.1)
        self.assertEqual(how["seen"], ("/ledger/entries", "Bearer t"))


class ANoAnswerIsNoGoodOne(unittest.TestCase):
    """R41-CF-2: what a person reads before a deployment."""

    def test_the_words(self):
        said, boots, open_ = {m: None for m in log_reconcile.ROUTE}, dict.fromkeys(owner_wire.MEMBERS, "b1"), set(owner_wire.MEMBERS)

        def client(m):
            def call(path, body):
                word_, approve = said.get(m) or (None, None)
                return {"boot": boots[m], "size": {"bytes": [1, 100]}, "asked": m in open_, "again": word_ and {"word": word(Refused(word_)), "approve": approve, "events": 1}}
            return NS(call=call)
        c = NS(root=None, rows={}, clients={m: client(m) for m in owner_wire.MEMBERS}, doc={"run": "r", "phase": "OPEN"}, next_due=None)

        def reads():
            with patch.object(coordinator_repair, "says", lambda c: None):
                return coordinator_repair.inspect(c)["would_not_start_again"]
        self.assertEqual({m: (v["says"], v["last_answer"]) for m, v in reads().items()}, {m: ("NOBODY_HAS_ASKED_YET", None) for m in log_reconcile.ROUTE})
        with patch.object(condition, "own", lambda root: {"x": [1, 100]}):
            c.condition = look = condition.Condition(c)
            now = 1798480000

            def asked(at):
                look.measure(at)
                return [n["what"] for n in look.notices({m: {"boot": b} for m, b in boots.items()}, at)]
            said["legal"], said["compliance"] = (log_reconcile.AGAIN, "a" * 16), (log_reconcile.SILENT, None)
            self.assertEqual(asked(now), ["a" * 16])
            first = "2026-12-28 17:46 UTC"
            self.assertEqual(reads(), {"finance": {"says": "WOULD_START_AGAIN", "last_answer": first}, "legal": {"says": "WOULD_NOT_START_AGAIN", "last_answer": first, "approve": "a" * 16, "first": advice.void("legal", "a" * 16, 1)}, "compliance": {"says": "COULD_NOT_BE_ASKED", "last_answer": None}})
            # the Ledger is away: what was known stands, with the time of the answer
            said.update(dict.fromkeys(said, (log_reconcile.SILENT, None)))
            self.assertEqual(asked(now + 3601), ["a" * 16])
            self.assertEqual({m: (v["says"], v["last_answer"]) for m, v in reads().items()}, {"finance": ("COULD_NOT_BE_ASKED", first), "legal": ("WOULD_NOT_START_AGAIN", first), "compliance": ("COULD_NOT_BE_ASKED", None)})
            said.update(dict.fromkeys(said))
            self.assertEqual(asked(now + 3601 + 300), ["a" * 16])
            self.assertEqual(asked(now + 3601 + 700), [])  # asked again soon, and a real answer ends it
            self.assertEqual({v["says"] for v in reads().values()}, {"WOULD_START_AGAIN"})
            said["legal"] = (log_reconcile.FATAL, None)
            self.assertEqual(asked(now + 9000), [None])
            boots["legal"], said["legal"] = "b2", None  # it was put right and started again
            self.assertEqual((asked(now + 9010), reads()["legal"]["says"]), ([], "NOBODY_HAS_ASKED_YET"))
            asked(now + 9020)
            self.assertEqual(reads()["legal"]["says"], "WOULD_START_AGAIN")
            open_.discard("legal")  # it is shut: no answer of it is a yes (R42-CF, closed_says_yes)
            asked(now + 9020 + 3601)
            self.assertEqual(reads()["legal"]["says"], "NOBODY_HAS_ASKED_YET")
            open_.add("legal")
            asked(now + 9020 + 3670)  # and it is asked soon
            self.assertEqual(reads()["legal"]["says"], "WOULD_START_AGAIN")


class EachRule(unittest.TestCase):
    """R41-CF-5: a rule that can be taken away without a red test is none."""

    def test_a_ledger_that_is_older_than_the_service(self):
        """An older volume of the Ledger comes back under a service that works. No voiding heals that, and it is never said to start again."""
        for member in log_reconcile.ROUTE:
            with self.subTest(member), tempfile.TemporaryDirectory() as base:
                r = real_business.Business(base)
                self.addCleanup(r.end)
                r.everybody()
                r.begin()
                r.pays()
                r.end("ledger", clean=True)
                shutil.copytree(r.stores["ledger"], Path(base) / "older")
                r.start("ledger")
                self.assertEqual(getattr(Writes(r), member)()(), 200)
                o = TheQuestion.supervisor(self, r, member)
                self.assertIsNone(log_reconcile.starts_again(o, 9))
                r.end("ledger", clean=True)
                shutil.rmtree(r.stores["ledger"])
                shutil.copytree(Path(base) / "older", r.stores["ledger"])
                r.start("ledger")
                self.assertEqual(log_reconcile.starts_again(o, 9), (log_reconcile.FATAL, None, 0))
                r.end(member, clean=True)
                with self.assertRaisesRegex(real_business.No, "refusing to start"):
                    r.start(member)

    def test_a_voiding_that_leaves_something(self):
        for code, left, good in ((200, [], True), (200, ["x"], False), (500, [], False), (200, None, False)):
            o = NS(member="legal", boot="b", root=NOWHERE, journal=NS(doc={}), headers=dict, env={}, would_void=None, launch=lambda *a, **k: None, stop_for_good=lambda: None,
                   req=lambda *a: (200, {"fatal": [], "epoch": "e", "head_sha256": "h", "voidable": {"lines": [], "event_ids": ["a"]}}))
            o.reconcile = log_reconcile.plan(o, 1)[0]
            with patch.object(log_reconcile, "say", lambda *a, **k: None):
                if good:
                    log_reconcile.settle(o, lambda *a: (code, {"remaining_problems": left}))
                else:
                    with self.assertRaisesRegex(Refused, log_reconcile.UNREAD):
                        log_reconcile.settle(o, lambda *a: (code, {"remaining_problems": left}))

    def test_seo_that_is_not_whole_after_it_settled(self):
        for code, whole, valid, good in ((200, True, True, True), (200, False, True, False), (200, True, False, False), (503, True, True, False)):
            with self.subTest(code=code, whole=whole, valid=valid), tempfile.TemporaryDirectory() as base:
                source, ended = Path(base) / "seo", []
                source.mkdir()
                (source / "pending.line").write_text("x")
                o = NS(member="seo", boot="b", source=source, root=Path(base), headers=dict, launch=lambda *a, **k: None, stop_for_good=lambda ended=ended: ended.append(1), req=lambda *a, code=code, whole=whole, valid=valid: (code, {"integrity": {"ok": whole}, "ledger_valid": valid}))
                with patch.object(log_reconcile, "say", lambda *a, **k: None), contextlib.ExitStack() as stack:
                    if not good:
                        stack.enter_context(self.assertRaisesRegex(Refused, log_reconcile.SILENT))
                    log_reconcile.take_in(o)
                self.assertEqual((ended, (source / "pending.line").exists()), ([1] if good else [], not good))

    def test_an_outage_of_the_ledger_does_not_stop_a_reopening(self):
        """The Ledger may be the one that this reopening brings back."""
        o = NS(phase="OPEN", child=NS(), member="legal", boot="b", headers=dict, application=NS(works=lambda s: False), source=None, guard=1)
        with patch.object(owner_rearm, "first"), patch.object(owner_rearm, "require_quiescent"), patch("cold_capture.entries", lambda source: ["store"]):
            for says, good in ((None, True), ((log_reconcile.SILENT, None, 0), True), ((log_reconcile.AGAIN, "a", 1), False), ((log_reconcile.FATAL, None, 0), False)):
                with patch.object(log_reconcile, "starts_again", lambda o, says=says: says):
                    if good:
                        self.assertEqual(owner_rearm.check(o, {}), {"member": "legal", "boot": "b", "ready": True})
                    else:
                        with self.assertRaisesRegex(Refused, says[0]):
                            owner_rearm.check(o, {})

    def test_an_audit_that_is_done_at_this_very_moment(self):
        """It stays done, and is not counted as cut off."""
        done = NS(lock=threading.RLock(), running_audits={"a", "b"}, audits={"a": {"status": "completed"}, "b": {"status": "running"}}, mark_interrupted_audits=lambda: None, close=lambda: None)
        self.assertEqual((cold_shutdown.cut_off(done), done.running_audits), ((1, 2), set()))

    def test_a_request_that_is_no_audit_never_ends_as_clean(self):
        class Service:
            def __init__(self, audits):
                self.lock, self.closed, self.running_audits, self.audits = threading.RLock(), False, set(audits), {a: {"status": "running"} for a in audits}

            def mark_interrupted_audits(self):
                pass

            def close(self):
                self.closed = True
        for audits, requests, good in ((0, 0, True), (1, 1, True), (0, 1, False), (1, 2, False), (2, 2, True)):
            with self.subTest(audits=audits, requests=requests):
                go = threading.Event()
                threads = [threading.Thread(target=go.wait, args=(20,), name="AnyIO worker thread", daemon=True) for _ in range(requests)]
                for t in threads:
                    t.start()
                try:
                    if good:
                        said = cold_shutdown.finish(Service(range(audits)), cold_shutdown.Workers(), .3)
                        self.assertEqual((said["audits_cut_off"], said["audits_left"], said["service_closed"]), (audits, requests, True))
                    else:
                        with self.assertRaisesRegex(RuntimeError, "native request worker remains"):
                            cold_shutdown.finish(Service(range(audits)), cold_shutdown.Workers(), .3)
                finally:
                    go.set()
                    for t in threads:
                        t.join()


class ANight(real.Books):
    happens = real.TheWalk.happens

    def open(self):
        """A business that is open, with its real supervisors and its first backup."""
        self.doCleanups()
        self.setUp()
        self.ordinary()
        self.backup()
        self.disaster()
        s = self.recovers()
        self.opens(s)
        self.w.noes.clear()
        return s.co, self.w.real

    def broken(self, r, member):
        """The first place at which the outage leaves something behind."""
        writes = Writes(r)
        for after in range(12):
            away(r, getattr(writes, member)(), after)
            if log_reconcile.starts_again(self.owners[member], 9) is not None:
                return
        self.fail("nothing is left behind")

    def night(self, c):
        """The due of the next night. -> the word of its refusal."""
        self.shift += 86400
        due = owner_wire.again(lambda: self.client.call("/status", {"kind": "scheduled_backup"}))["observer"]["monitoring"]["expected_due"]
        self.client.call("/submit", {"kind": "scheduled_backup", "due": due})
        self.soon(lambda: not c.scheduled_worker.is_alive(), 200)
        said = getattr(c, "refusal", None) or {}
        return said.get("word"), said.get("member")

    def test_a_night_and_one_deployment(self):
        for member in log_reconcile.ROUTE:
            with self.subTest(member):
                c, r = self.open()
                self.broken(r, member)
                boots = {m: o.boot for m, o in self.owners.items()}
                self.assertEqual(self.night(c), (word(Refused(log_reconcile.AGAIN)), member))
                self.assertEqual((self.gates(c), {m: o.boot for m, o in self.owners.items()}), ([True] * 6, boots))  # nobody was shut
                look = condition.Condition(c)
                look.measure(int(time.time()))
                notice = next(n for n in look.notices({}, int(time.time())) if n["word"] == "WOULD_NOT_START_AGAIN")
                schedule_state.notices([notice])
                told = []
                schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told.extend(lines), "x", {**notice, "since": 1})
                self.assertEqual(told[-1], "what to do: " + advice.void(member, notice["what"], notice["used"]))
                self.assertIn("%s set to %s voids" % (VARIABLE[member], notice["what"]), told[-1])
                # the business goes on, and the name stays the same
                r.ask("finance", "every_day")
                self.assertEqual(log_reconcile.starts_again(self.owners[member], 9)[1], notice["what"])
                self.w.env[member] = {VARIABLE[member]: notice["what"]}
                self.restarted([member], "0")
                now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
                opens = self_open.SelfOpen(c, now=lambda now=now: next(now))
                self.soon(lambda opens=opens: opens.look() == "FINE", 200)
                self.assertEqual((self.gates(c), self.w.noes, log_reconcile.starts_again(self.owners[member], 9)), ([True] * 6, [], None))
                self.shift += 86400
                self.a_day(c, 10)

    def test_an_older_volume_is_put_back(self):
        """Item 13: one approval of the founder, answered with 200, is lost with the volume. One line, as after a write that was cut off. What the coordinator has seen decides; whatever the variable says, nothing is voided."""
        for seen in (True, False):
            with self.subTest(seen):
                c, r = self.open()
                now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
                look = self_open.SelfOpen(c, now=lambda now=now: next(now))

                def looks(look=look):
                    for _ in range(3):
                        self.assertEqual(look.look(), "FINE")
                        time.sleep(4.1)
                looks()
                write = Writes(r).legal()
                store, older = self.owners["legal"].source, self.base / "older"
                shutil.rmtree(older, ignore_errors=True)
                shutil.copytree(store, older)
                self.assertEqual(write(), 200)
                if seen:
                    looks()
                known = condition.log_ends(c.root)["legal"]
                self.assertEqual(known[0] == (store / "legal_log.jsonl").stat().st_size, seen)
                self.gone(self.owners["legal"])
                r.end("legal")
                newer = self.base / "newer"
                shutil.rmtree(newer, ignore_errors=True)
                shutil.copytree(store, newer)
                shutil.rmtree(store)
                shutil.copytree(older, store)
                r.start("legal", LEGAL_RECONCILE_MODE="1")
                status, plan = r.route("legal", "GET", log_reconcile.ROUTE["legal"][0], log_reconcile.headers(self.owners["legal"]))
                self.assertEqual((status, len(json.loads(plan)["voidable"]["event_ids"]) > 0), (200, True))
                self.assertLessEqual(len(json.loads(plan)["voidable"]["lines"]), 1)
                name = log_reconcile.plan(self.owners["legal"], 9)[0]
                r.end("legal", clean=True)
                before = len(r.ask("ledger", "entered"))
                self.w.env["legal"] = {VARIABLE["legal"]: name if seen else "1"}
                self.owners["legal"] = self.deploy("legal")
                look.look()
                if seen:  # it is known before anybody is shut
                    self.assertEqual(self.told()["trouble"]["command"], advice.OLDER % {"who": "legal"})
                with contextlib.suppress(Refused):
                    repair_cli.operator_reopen(self.client)
                self.soon(lambda c=c: not c.normal_active, 200)
                look.look()
                self.assertEqual(sum(self.gates(c)[:5]), 4 if seen else 0)
                trouble = self.told()["trouble"]
                self.assertEqual((trouble["word"], trouble["command"]), (word(Refused(log_reconcile.OLDER if seen else log_reconcile.WAITS)), (advice.OLDER if seen else advice.VOID) % {"who": "legal"}))
                self.assertEqual(len(r.ask("ledger", "entered")), before)
                # as it says: the right one back, deployed again. Then the mail of that moment, and all are open
                self.gone(self.owners["legal"])
                r.end("legal")
                shutil.rmtree(store)
                shutil.copytree(newer, store)
                self.w.env["legal"] = {}
                self.owners["legal"] = self.deploy("legal")
                self.assertEqual(self.reads(c, look), ["repair reopen"])
                self.assertEqual([e for e in r.ask("ledger", "entered")[before:] if e["event_type"] == "reconcile"], [])  # nothing was declared void

    def agree(self, c):
        """Whatever is wrong between the five, asked of them as they stand."""
        states = {m: c.clients[m].call("/status", {"member": m, "boot": "discover"}) for m in owner_wire.MEMBERS}
        return {k: v for k, v in older_volumes.agree(c, states).items() if v}

    def test_a_refused_reopening_shuts_nobody(self):
        """Item 71. The other four are open and work. Legal is deployed, and lacks what the coordinator has not seen yet: one line, or more; or a write of it was cut off. The first try is refused before anybody is shut."""
        for what in ("one line", "more lines", "a write that was cut off"):
            with self.subTest(what):
                c, r = self.open()
                now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
                look = self_open.SelfOpen(c, now=lambda now=now: next(now))
                writes = Writes(r)
                write, store, right, older = writes.legal(), self.owners["legal"].source, self.base / "right", self.base / "older"
                self.assertEqual(look.look(), "FINE")
                for folder in (right, older):
                    shutil.rmtree(folder, ignore_errors=True)
                shutil.copytree(store, older)
                cut = what.startswith("a write")
                # The program was killed after the Ledger had vouched for its line and before it wrote it: that is the same volume without its last line, and only a person knows which it was. A write that is cut off before that
                # is seen by nobody before a start: the way of test_a_list_that_nobody_saw_in_time, as ever
                self.assertEqual(write(), 200)
                if what == "more lines":
                    self.assertEqual(writes.legal()(), 200)
                self.gone(self.owners["legal"])
                r.end("legal")
                shutil.copytree(store, right)
                shutil.rmtree(store)
                shutil.copytree(older, store)
                self.owners["legal"] = self.deploy("legal")
                before, boots = len(r.ask("ledger", "entered")), {m: o.boot for m, o in self.owners.items()}
                lacks = self.agree(c)
                self.assertEqual(lacks, {"older": [("legal", 3)]} if what == "more lines" else {"behind": ["legal"]})
                words, says = (log_reconcile.OLDER, advice.OLDER) if "older" in lacks else (log_reconcile.BEHIND, advice.BEHIND)
                for _ in range(2):
                    with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(Refused, word(Refused(words))):
                        repair_cli.operator_reopen(self.client)
                self.assertEqual((sum(self.gates(c)[1:]), {m: o.boot for m, o in self.owners.items()}, len(r.ask("ledger", "entered"))), (4, boots, before))
                self.soon(lambda look=look: look.look().startswith("STAYS_SHUT"))
                self.assertEqual(self.told()["trouble"]["command"], says % {"who": "legal"})
                if cut:  # no volume was put back: as before, the variable, the list, and Andre's word
                    self.w.env["legal"] = {VARIABLE["legal"]: "1"}
                    self.restarted(["legal"], "0", clean=False)
                    self.assertEqual(self.reads(c, look), ["repair reopen", advice.VOID % {"who": "legal"}])
                    self.w.env["legal"] = {VARIABLE["legal"]: self.owners["legal"].would_void}
                    self.restarted(["legal"], "0", clean=False)
                else:
                    self.gone(self.owners["legal"])
                    shutil.rmtree(store)
                    shutil.copytree(right, store)
                    self.owners["legal"] = self.deploy("legal")
                self.assertEqual(self.reads(c, look), ["repair reopen"])

    def reads(self, c, look, most=8):
        """A person who gives the command of the mail, as long as it is only that one, until all is open."""
        read = []
        for _ in range(most):
            self.soon(lambda: not c.normal_active, 200)
            for _ in range(3):
                look.look()
            trouble = self.told()["trouble"]
            if self.gates(c) == [True] * 6:
                break
            if trouble is None:  # it still tries by itself
                continue
            read.append(trouble["command"])
            if trouble["command"] != "repair reopen":
                break
            with contextlib.suppress(Refused):
                repair_cli.operator_reopen(self.client)
        self.assertEqual(self.gates(c) == [True] * 6, read[-1] == "repair reopen", read)
        return read

    def test_a_list_that_nobody_saw_in_time(self):
        """Item 30: a write that was cut off, and the service is deployed before anybody has seen it. Each mail is done to the letter; the last one is one command."""
        c, r = self.open()
        now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
        look = self_open.SelfOpen(c, now=lambda: next(now))
        self.assertEqual(look.look(), "FINE")
        self.broken(r, "legal")
        before = len(r.ask("ledger", "entered"))
        self.restarted(["legal"], "0")
        self.assertEqual(self.reads(c, look)[-1], advice.NOT_READY % {"who": "legal"})
        self.w.env["legal"] = {VARIABLE["legal"]: "1"}
        self.restarted(["legal"], "0", clean=False)
        self.assertEqual(self.reads(c, look), ["repair reopen", advice.VOID % {"who": "legal"}])
        self.gone(self.owners["legal"])  # its log names the list; here the service is asked once more
        r.end("legal")
        r.start("legal", LEGAL_RECONCILE_MODE="1")
        name = log_reconcile.plan(self.owners["legal"], 9)[0]
        r.end("legal", clean=True)
        self.assertEqual(len(r.ask("ledger", "entered")), before)
        self.w.env["legal"] = {VARIABLE["legal"]: name}
        self.owners["legal"] = self.deploy("legal")
        self.assertEqual(self.reads(c, look), ["repair reopen"])
        self.assertEqual((self.gates(c), log_reconcile.starts_again(self.owners["legal"], 9)), ([True] * 6, None))

    def test_whether_they_are_of_one_age_is_seen_without_a_start(self):
        """The real logs of the four and the real Ledger, before and after each has written; and a sound service is not touched by a try that cannot succeed."""
        c, r = self.open()
        now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
        look = self_open.SelfOpen(c, now=lambda: next(now))
        self.assertEqual(self.agree(c), {})
        for m in ("ledger", "legal"):
            shutil.copytree(self.owners[m].source, self.base / "moment" / m)
        writes = Writes(r)
        for member in ("legal", "finance", "compliance"):
            self.assertEqual(getattr(writes, member)()(), 200)
            self.assertEqual(self.agree(c), {}, member)
        for _ in range(3):
            self.assertEqual(look.look(), "FINE")
            time.sleep(4.1)
        for m in five_owners.MEMBERS:
            self.gone(self.owners[m])
            r.end(m)
            shutil.copytree(self.owners[m].source, self.base / "right" / m)
        for m in ("ledger", "legal"):
            shutil.rmtree(self.owners[m].source)
            shutil.copytree(self.base / "moment" / m, self.owners[m].source)
        for m in five_owners.MEMBERS:
            self.owners[m] = self.deploy(m)
        look.look()
        self.assertEqual(self.agree(c), {"ahead": ["finance", "compliance"]})
        for _ in range(2):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(Refused, word(Refused(log_reconcile.OLDER))):
                repair_cli.operator_reopen(self.client)
        known = (c.root / condition.LOG_ENDS).read_bytes()  # and a coordinator that has never seen them, on a new volume of its own
        for name in (condition.LOG_ENDS, condition.SECOND):
            (c.root / name).unlink()
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(Refused, word(Refused(log_reconcile.OLDER))):
            repair_cli.operator_reopen(self.client)
        look.look()
        self.assertEqual((self.told()["trouble"]["member"], self.told()["trouble"]["command"]), ("ledger", advice.OLDER % {"who": "ledger"}))
        (c.root / condition.LOG_ENDS).write_bytes(known)
        for m in ("finance", "compliance", "seo"):  # not one byte
            self.assertEqual((self.owners[m].source / log_reconcile.LOG[m]).read_bytes(), (self.base / "right" / m / log_reconcile.LOG[m]).read_bytes())
        for m in ("ledger", "legal"):
            self.gone(self.owners[m])
            shutil.rmtree(self.owners[m].source)
            shutil.copytree(self.base / "right" / m, self.owners[m].source)
            self.owners[m] = self.deploy(m)
        self.assertEqual(self.reads(c, look), ["repair reopen"])

    def test_the_ledger_alone_is_older(self):
        """Fault 3: the mail named Legal, which is sound, without end. It names the Ledger; nothing opens it but the right volume."""
        c, r = self.open()
        now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
        look = self_open.SelfOpen(c, now=lambda: next(now))
        shutil.copytree(self.owners["ledger"].source, self.base / "older-ledger")
        self.assertEqual(Writes(r).legal()(), 200)
        for _ in range(3):
            self.assertEqual(look.look(), "FINE")
            time.sleep(4.1)
        store = self.owners["ledger"].source

        def volume(other, to=None):
            self.gone(self.owners["ledger"])
            r.end("ledger")
            if to:
                shutil.copytree(store, to)
            shutil.rmtree(store)
            shutil.copytree(other, store)
            self.owners["ledger"] = self.deploy("ledger")
            look.look()
        volume(self.base / "older-ledger", self.base / "newer-ledger")
        self.assertEqual((self.told()["trouble"]["member"], self.told()["trouble"]["command"]), ("ledger", advice.OLDER % {"who": "ledger"}))
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Refused):
            repair_cli.operator_reopen(self.client)
        volume(self.base / "newer-ledger")
        self.assertEqual(self.reads(c, look), ["repair reopen"])

    def test_a_reopening_shuts_nobody_for_it(self):
        c, r = self.open()
        self.broken(r, "legal")
        self.restarted(["seo"], "0")
        look = self_open.SelfOpen(c)
        self.soon(lambda: look.look() == "STAYS_SHUT_TOO_OFTEN")
        self.assertEqual([m for m, o in self.owners.items() if not o.front.opened], ["seo"])
        trouble = self.told()["trouble"]
        self.assertEqual((trouble["word"], trouble["member"]), (word(Refused(log_reconcile.AGAIN)), "legal"))
        self.assertEqual(trouble["command"], advice.VOID % {"who": "legal"})
        # as it says: its name, and it is deployed again; the four others and the entrance come back with it
        name = log_reconcile.starts_again(self.owners["legal"], 9)[1]
        self.w.env["legal"] = {VARIABLE["legal"]: name}
        self.restarted(["legal"], "0")
        repair_cli.operator_reopen(self.client)
        self.soon(lambda: look.look() == "FINE", 200)
        self.assertEqual((self.gates(c), self.w.noes), ([True] * 6, []))

    def test_seo_is_killed_in_the_middle_of_a_write(self):
        for anchored in (True, False):
            with self.subTest(anchored=anchored):
                c, r = self.open()
                with self.assertRaises(real_business.No):
                    r.ask("seo", "cut_off", r.clients[0].tenant, anchored)
                o = self.owners["seo"]
                self.assertTrue((o.source / "pending.line").exists())
                self.restarted(["seo"], "0", clean=False)
                repair_cli.operator_reopen(self.client)
                now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
                opens = self_open.SelfOpen(c, now=lambda now=now: next(now))
                self.soon(lambda opens=opens: opens.look() == "FINE", 200)
                o = self.owners["seo"]
                self.assertEqual((self.gates(c), self.w.noes, [p.name for p in Path(o.source).iterdir() if p.name.startswith("pending")]), ([True] * 6, [], []))
                self.shift += 86400
                self.a_day(c, 10)


for name in [n for n in dir(real.Books) if n.startswith("test_")]:
    setattr(ANight, name, ANight.__dict__.get(name))

if __name__ == "__main__":
    unittest.main()
