"""Condition A of round 9, item 8: a service empties its own volume only after a restore of exactly this copy that was never opened. Every other kind of volume that
the programs can make is refused with a word, and nothing on it changes. The volumes are made by the real programs (test_a_whole_role)."""
import contextlib
import copy
import fcntl
import json
import os
import shutil
import stat
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path
import coordinator
import five_owners as five
import left_in_order
import original_repair
import recovery_owner_boot
import recovery_service
import repair_cli
import restore_again
import self_open
import test_a_whole_role as whole
from owner_wire import MEMBERS, Refused, canonical
from test_a_whole_role import LOCATOR, TOKEN

ANOTHER = {**LOCATOR, "snapshot": "9" * 64}
AGAIN = ("AGAIN", "AWAY", "FRESH")


def tree(root):
    """Every name, kind, right, length and byte."""
    out = {}
    for p in [root, *sorted(root.rglob("*"))]:
        st = p.lstat()
        out[str(p.relative_to(root))] = (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), st.st_mtime_ns, st.st_ino, os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else sorted(x.name for x in p.iterdir()))
    return out


class Volumes(whole.TheRecovery):
    """Copies of the five volumes, each at a moment of the life of a business."""

    def setUp(self):
        self.kinds = {}
        super().setUp()

    def made(self, m):
        (self.base / m / m).mkdir(parents=True, exist_ok=True)  # as on a real volume
        return super().made(m)

    def keep(self, kind, members=MEMBERS):
        for m in members:
            shutil.copytree(self.base / m, self.base / "kept" / kind / m, symlinks=True)
        self.kinds[kind] = tuple(members)

    def said(self, root, m, locator=LOCATOR):
        """What every program says that could touch it. All of them say the same, and change nothing."""
        before = tree(root)
        words = set()
        with contextlib.suppress(Refused):
            words.add(restore_again.look(root, m, locator))
        cfg = {"member": m, "app_env": {}, "coord_token": TOKEN, "backup_password": "p" * 40, "runtime_inputs": {}, "transport_credentials": {"key_id": "k" * 25, "key": "s" * 31}}
        nobody = lambda *a, **k: self.fail("this must not be reached")  # noqa: E731
        boot = recovery_owner_boot.RestoreBoot(cfg, root=root, restore=nobody, construct=nobody, prerequisites=nobody, front=None)
        body = {"action": "recovery-restore", "member": m, "locator": locator}
        if not words:
            for ask in (lambda: restore_again.look(root, m, locator), lambda: restore_again.put_away(root, m, locator, lambda: None), lambda: boot.dispatch("/status", {**body, "boot": "discover"}),
                        lambda: boot.dispatch("/submit", {**body, "boot": boot.boot, "try": "7" * 32, "operation": "restore-" + whole.hashlib.sha256(canonical({"member": m, "locator": locator})).hexdigest()})):
                with self.assertRaises(Refused) as no:
                    ask()
                words.add(str(no.exception))
            self.assertIsNone(boot.worker)
        self.assertEqual((tree(root), len(words)), (before, 1), words)
        return words.pop()

    def judged(self, wanted):
        """Each kept volume, and a copy of it that was put back."""
        for kind, members in self.kinds.items():
            for m in members:
                for back in (False, True):
                    with self.subTest(kind, member=m, back=back):
                        root = self.base / "kept" / kind / m
                        if back:
                            shutil.copytree(root, root.with_name(m + "-back"), symlinks=True)
                            root = root.with_name(m + "-back")
                        self.assertEqual(self.said(root, m), wanted[kind][m] if type(wanted[kind]) is dict else wanted[kind])
                        self.assertNotIn(self.said(root, m, ANOTHER), AGAIN)


class NobodyElsesVolume(Volumes):
    owner_of_a_store = five.Owner

    def test_a_business_that_was_never_recovered(self):
        for m in MEMBERS:
            (self.base / m / m / "the-original").write_bytes(b"of a client")
        c = self.w.c = coordinator.Coordinator(self.base / "coordinator", TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        self.keep("came up, and never got an order")
        for m in MEMBERS:
            root = self.base / "kept/only its store" / m
            shutil.copytree(self.base / m / m, root / m)
            (root / "control").mkdir()
        self.kinds["only its store"] = MEMBERS
        real = coordinator.Coordinator.publish
        with patch.object(coordinator.Coordinator, "publish", lambda c: (self.keep("a first start before its opening"), real(c))[1]):
            self.assertTrue(c.begin(False))
        self.keep("open since a first start")
        five_effect = five.Owner.effect

        def effect(o, action, run):
            out = five_effect(o, action, run)
            if o.member == MEMBERS[-1] and action in ("seal", "upload", "cleanup") or o.member == "ledger" and action == "retire":
                self.keep("in a backup, at " + action)
            return out
        with patch.object(five.Owner, "effect", effect):
            self.a_day(c)
        self.keep("after a backup")
        repair_cli.operator_reopen(self.client)
        self.soon(lambda: self_open.SelfOpen(c).look() == "FINE")
        self.keep("opened again by a person")
        for m in MEMBERS:
            left_in_order.leave(self.owners[m], 5)
        self.keep("ended in good order")
        self.assertEqual(len(self.kinds), 11)
        self.judged(dict.fromkeys(self.kinds, restore_again.FOREIGN))


class TheVolumesOfARecovery(Volumes):
    def test_from_its_first_opening_on(self):
        s = self.role()
        publish, line = five.Owner.effect, recovery_service.Service.line
        opened = []

        def effect(o, action, run):
            out = publish(o, action, run)
            if action == "publish":
                opened.append(o.member)
                if len(opened) < 5:
                    self.keep("%d of 5 opened" % len(opened))
            return out

        def passed(service, result):
            line(service, result)
            self.keep("everything is proved")
        with patch.object(five.Owner, "effect", effect), patch.object(recovery_service.Service, "line", passed):
            self.order()
            self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual(s.state, "OPEN")
        self.keep("recovered and open")
        self.a_day(s.co)
        self.keep("recovered, after a backup")
        repair_cli.operator_reopen(self.client)
        self.keep("recovered, opened again by a person")
        for m in MEMBERS:
            left_in_order.leave(self.owners[m], 5)
        self.keep("recovered, ended in good order")
        wanted = {kind: restore_again.OPENED for kind in self.kinds}
        wanted["everything is proved"] = "AGAIN"  # nobody has seen it open yet: only the role knows of the line, and it lets nobody be asked after it
        for n in range(1, 5):
            wanted["%d of 5 opened" % n] = {m: restore_again.OPENED if m in opened[:n] else "AGAIN" for m in MEMBERS}
        self.judged(wanted)

    def test_the_role_lost_its_volume_after_the_line(self):
        """Condition B: a fresh role with the same trigger. The services that are open refuse, nobody is touched, and all others are as they were."""
        for number in range(1, 6):
            with self.subTest(number):
                self.doCleanups()
                self.setUp()
                s, real, opened = self.role(), five.Owner.effect, []

                def effect(o, action, run, opened=opened, real=real, number=number):
                    if action == "publish" and len(opened) == number:
                        raise whole.Killed
                    if action == "publish":
                        opened.append(o.member)
                    return real(o, action, run)
                with patch.object(five.Owner, "effect", effect):
                    self.order()
                    self.soon(lambda s=s: s.state not in ("CHECKS", "RUNNING"))
                self.assertEqual((s.state, len(opened)), ("OPEN" if number == 5 else "REOPEN", number))
                self.ends(s)
                shutil.rmtree(self.base / "recover")
                self.s = None
                s = self.deployed()
                before = {m: tree(self.base / m) for m in MEMBERS}
                self.order()
                self.soon(lambda s=s: not s.worker.is_alive())
                self.assertEqual((s.state, s.tries, s.why), ("WAIT", 0, {"word": "THIS_SERVICE_WAS_OPENED_AFTER_ITS_RESTORE", "member": ",".join(MEMBERS[:number + 1])}))  # also the one whose opening was only begun
                self.assertEqual({m: tree(self.base / m) for m in MEMBERS}, before)
                self.assertEqual({m for m, o in self.owners.items() if o.front.opened}, set(opened))  # and those that are open stay open

    def test_the_role_lost_its_volume_at_the_line(self):
        """Nobody was opened, and every service says so: from the start."""
        s, real = self.role(), recovery_service.Service.line

        def line(service, result):
            real(service, result)
            raise whole.Killed
        with patch.object(recovery_service.Service, "line", line):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.ends(s)
        shutil.rmtree(self.base / "recover")
        self.s = None
        self.goes_well(self.deployed(), 1)

    def broken(self):
        """What a try that broke off before the line leaves on a volume."""
        s = self.role()
        self.says_no["the money"] = OSError()
        self.order()
        self.soon(lambda: not s.worker.is_alive())
        for m in MEMBERS:
            (self.base / m / "control/child-1.log").write_bytes(b"what it said")
            (self.base / m / "control/leftovers").mkdir()
        self.keep("a try that broke off")
        return self.base / "kept/a try that broke off"

    def test_a_volume_that_does_not_say_it_clearly(self):
        kept = self.broken()
        control = Path("control")

        def change(name, **more):
            return lambda root: (root / control / name).write_bytes(canonical({**json.loads((root / control / name).read_bytes()), **more}))

        def operation(action):
            def do(root):
                j = json.loads((root / control / "owner-state.json").read_bytes())
                j["operations"]["x"] = {"run": j["run"], "action": action, "phase": "PENDING"}
                (root / control / "owner-state.json").write_bytes(canonical(j))
            return do
        gone = lambda name: lambda root: (root / control / name).unlink()  # noqa: E731
        torn = lambda name: lambda root: (root / control / name).write_bytes((root / control / name).read_bytes()[:-3])  # noqa: E731
        link = lambda path: lambda root: (root / path).symlink_to(self.base)  # noqa: E731
        O, U, F, A = restore_again.OPENED, restore_again.UNCLEAR, restore_again.FOREIGN, restore_again.ANOTHER
        cases = [("a publication that was only begun", operation("publish"), O), ("a backup that was only begun", operation("close"), O), ("a number", change("owner-state.json", number=1), O), ("a next run", change("owner-state.json", next_run="x"), O),
                 ("a last good backup", change("owner-state.json", last_success={"run": "x"}), O), ("a last good backup of none", change("owner-state.json", last_success=None), O), ("a backup", lambda root: (root / "backup/x").mkdir(parents=True), O),
                 ("the backup folder is a link", lambda root: ((root / "backup").rmdir(), (root / "backup").symlink_to(self.base)), O), ("a file of a reopening", lambda root: (root / "control/idle-rearm.json").write_bytes(b"{}"), O), ("a note", lambda root: (root / "control/left-in-order.json").write_bytes(b"{}"), O),
                 ("no intent", gone("member-restore-intent.json"), F), ("torn intent", torn("member-restore-intent.json"), U), ("intent of another copy", change("member-restore-intent.json", catalog_sha256="0" * 64), A), ("intent of another set", change("member-restore-intent.json", set_id="cold-" + "0" * 32), A),
                 ("intent of another service", change("member-restore-intent.json", member="nobody"), U), ("no end of the restore", gone("member-restore-complete.json"), U), ("torn end", torn("member-restore-complete.json"), U), ("another end", change("member-restore-complete.json", manifest_sha256="0" * 64), U),
                 ("no control file", gone("owner-state.json"), U), ("torn control file", torn("owner-state.json"), U), ("control file of another service", change("owner-state.json", member="nobody"), U), ("an unreadable note of a removal", lambda root: (root / "control/member-restore-away.json").write_bytes(b"{"), U),
                 ("a removal for another copy", lambda root: (root / "control/member-restore-away.json").write_bytes(canonical({"schema": "member-restore-away-v1", "member": root.name.split("-")[0], "locator": ANOTHER})), A),
                 ("a link in the control folder", link("control/child-2.log"), U), ("the store is a link", lambda root: (shutil.rmtree(root / root.name.split("-")[0]), (root / root.name.split("-")[0]).symlink_to(self.base / "elsewhere")), U)]
        (self.base / "elsewhere").mkdir()
        (self.base / "elsewhere/of-somebody").write_bytes(b"x")
        cases += [("a link in the store", lambda root: (root / root.name.split("-")[0] / "x").symlink_to(self.base / "elsewhere"), U), ("a second name of a file", lambda root: os.link(self.base / "elsewhere/of-somebody", root / root.name.split("-")[0] / "x"), U)]
        for n, (what, spoil, word) in enumerate(cases):
            for m in ("ledger", "finance"):
                with self.subTest(what, member=m):
                    root = kept / ("%s-%d" % (m, n))
                    shutil.copytree(kept / m, root, symlinks=True)
                    self.assertEqual(restore_again.look(root, m, LOCATOR), "AGAIN")
                    spoil(root)
                    self.assertEqual(self.said(root, m), word)
        for name in ("owner-state.json", "child-1.log"):  # both are gone: the record says that there was a control file
            for p in (kept / "seo/control").glob(name):
                p.unlink()
        (kept / "seo/control/leftovers").rmdir()
        self.assertEqual(self.said(kept / "seo", "seo"), U)

    def test_putting_away(self):
        """Only what the restore has made, and all of it; the volume is then as fresh as before the first try."""
        kept = self.broken()
        away = lambda root, ended=lambda: None: restore_again.put_away(root, "legal", LOCATOR, ended)  # noqa: E731
        beside = {p: tree(kept / p) for p in MEMBERS if p != "legal"}
        root = kept / "legal"
        for name in ("backup",):
            self.assertTrue((root / name).is_dir())
        (root / "lost+found").mkdir()
        full = tree(root)
        for lock in (root / "control/owner-state.lock", root / "legal" / original_repair.LOCK["legal"]):  # somebody still holds it
            fd = os.open(lock, os.O_RDWR)
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaisesRegex(Refused, "does not end"):
                away(root)
            os.close(fd)
            self.assertEqual(tree(root), full)
        with self.assertRaisesRegex(Refused, "x"):
            away(root, lambda: (_ for _ in ()).throw(Refused("x")))
        self.assertEqual(tree(root), full)

        def changes():  # between the first look and the first removal
            j = json.loads((root / "control/owner-state.json").read_bytes())
            (root / "control/owner-state.json").write_bytes(canonical({**j, "number": 1}))
        with self.assertRaisesRegex(Refused, "was opened"):
            away(root, changes)
        self.assertTrue((root / "legal/store").exists())
        shutil.rmtree(root)
        self.kinds.clear()
        shutil.copytree(self.base / "legal", root, symlinks=True)
        self.assertEqual(away(root), "AGAIN")
        self.assertEqual(sorted(str(p.relative_to(root)) for p in root.rglob("*")), ["backup", "control", "control/owner-state.lock", "legal"])
        self.assertEqual((stat.S_IMODE((root / "legal").stat().st_mode), restore_again.look(root, "legal", LOCATOR), away(root)), (0o700, "FRESH", "FRESH"))
        self.assertEqual({p: tree(kept / p) for p in beside}, beside)

    def test_cut_off_at_every_removal(self):
        """It goes on emptying; meanwhile it is taken for no store and for no empty volume."""
        self.broken()
        real, at, runs = restore_again.remove, 0, 0
        sys.path.insert(0, str(_runtime_path.RUNTIME.parent))
        self.addCleanup(sys.path.pop, 0)
        import launcher
        while True:
            root, seen = self.base / "cut" / str(at) / "finance", []
            shutil.copytree(self.base / "finance", root, symlinks=True)

            def remove(path, seen=seen, at=at):
                if len(seen) == at:
                    raise whole.Killed
                seen.append(path)
                real(path)
            with patch.object(restore_again, "remove", remove), contextlib.suppress(whole.Killed):
                restore_again.put_away(root, "finance", LOCATOR, lambda: None)
                break
            self.assertEqual((restore_again.look(root, "finance", LOCATOR), self.said(root, "finance", ANOTHER), restore_again.unfinished(root)), ("AWAY", restore_again.ANOTHER, True))
            with patch.object(launcher, "config", lambda env, argv: {"recovery": False, "member": "finance", "app_env": {}}), patch("capacity_policy.initialize"), patch.object(launcher.os, "getuid", lambda: 0), patch("volume_layout.member_root", lambda *a, root=root: root), \
                    patch.object(launcher, "prerequisites", lambda cfg: self.fail("no ordinary service starts here")):
                with self.assertRaisesRegex(ValueError, "cut off"):
                    launcher.main()
            self.assertEqual((restore_again.put_away(root, "finance", LOCATOR, lambda: None), restore_again.look(root, "finance", LOCATOR), restore_again.unfinished(root)), ("AWAY", "FRESH", False))
            at += 1
        self.assertGreater(at, 5)

    def test_an_application_that_does_not_end(self):
        s = self.role()
        self.says_no["the money"] = OSError()
        self.order()
        self.soon(lambda: not s.worker.is_alive())
        self.says_no.clear()
        before = tree(self.base / "ledger")
        clock = NS(monotonic=lambda n=iter(range(0, 10 ** 6, 5)): next(n), sleep=lambda s: None)
        with patch("owner.absent", lambda pid: False), patch.object(recovery_owner_boot, "time", clock), patch.object(recovery_owner_boot.os, "killpg", lambda *a: None):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((s.state, s.why), ("WAIT", {"word": "ITS_PROGRAM_DOES_NOT_END_DEPLOY_IT_AGAIN_FIRST", "member": "ledger"}))
        self.assertEqual({k: v for k, v in tree(self.base / "ledger").items()}, before)
        self.waits("ledger")  # as it says
        self.goes_well(s, 3)


@unittest.skipUnless(os.geteuid() == 0, "the supervisor of a service runs as root")
class TheRealSupervisor(unittest.TestCase):
    """Two tries in one container with the real owner.Owner: its ports, its locks and its folder are free again for the second one. Only the application is a stand-in."""

    def test_the_emptied_folder_belongs_to_the_supervisor_again(self):
        """A restore and a start give the store to the application's user; the next restore refuses a folder that is not its own."""
        import tempfile
        import member_restore
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("legal", "control"):
            (root / name).mkdir(mode=0o700)
        proof = {"schema": "member-restore-v1", "member": "legal", "set_id": LOCATOR["set_id"], "catalog_snapshot": LOCATOR["snapshot"], "catalog_sha256": LOCATOR["catalog_sha256"], "snapshot": "2" * 64, "manifest_sha256": "3" * 64, "application_start": "NOT_PERFORMED"}
        for name in ("intent", "complete"):
            (root / "control" / ("member-restore-%s.json" % name)).write_bytes(canonical(proof))
        (root / "legal/store").write_bytes(b"x")
        os.chown(root / "legal", 10001, 10001)
        with self.assertRaisesRegex(Exception, "OWNED_DIRECTORY"):
            member_restore._directory(root / "legal")
        self.assertEqual(restore_again.put_away(root, "legal", LOCATOR, lambda: None), "AGAIN")
        member_restore._directory(root / "legal")
        self.assertEqual((os.listdir(root / "legal"), os.listdir(root / "control")), ([], ["owner-state.lock"]))

    def test_a_second_try(self):
        import http.client
        import owner
        import subprocess
        import tempfile
        from cold_front import Front
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("legal", "control", "backup"):
            (root / name).mkdir(mode=0o700)
        env = {"LEGAL_DATA_DIR": "/data/legal", "LEGAL_SERVICE_TOKEN": "t", "LEDGER_SERVICE_URL": "http://x", "LEGAL_COMPLIANCE_URL": "http://x"}
        cfg = {"member": "legal", "app_env": env, "coord_token": TOKEN, "backup_password": "p" * 40, "runtime_inputs": {}, "transport_credentials": {"key_id": "k" * 25, "key": "s" * 31}}

        def restore(member, password, credentials, locator):
            proof = {"schema": "member-restore-v1", "member": member, "set_id": locator["set_id"], "catalog_snapshot": locator["snapshot"], "catalog_sha256": locator["catalog_sha256"], "snapshot": "2" * 64, "manifest_sha256": "3" * 64, "application_start": "NOT_PERFORMED"}
            for name in ("intent", "complete"):
                (root / "control" / ("member-restore-%s.json" % name)).write_bytes(canonical(proof))
            (root / "legal/store").write_bytes(b"x")
            return proof
        import dual_stack
        if not Path("/run/cold").exists():
            self.addCleanup(lambda: Path("/run/cold").exists() and Path("/run/cold").rmdir())
        real = dual_stack.DualStackMixin.__init__
        plain = lambda server, address, *a, **k: real(server, ("127.0.0.1", address[1]), *a, **k)  # noqa: E731  (this machine may have no IPv6)
        for thing, name, value in ((os, "chown", lambda *a: None), (sys, "stdout", whole.io.StringIO()), (dual_stack.DualStackMixin, "__init__", plain)):
            self.enterContext(patch.object(thing, name, value))
        try:
            with patch("volume_layout.member_root", lambda *a: root):
                front = Front({"legal": 27000}, bind="::", port=27001)
                boot = recovery_owner_boot.RestoreBoot(cfg, root=root, restore=restore, construct=owner.Owner, prerequisites=lambda cfg: None, front=front)
                seen = []
                for n in range(3):
                    body = {"action": "recovery-restore", "member": "legal", "locator": LOCATOR, "boot": boot.boot, "try": str(n) * 32, "operation": "restore-" + whole.hashlib.sha256(canonical({"member": "legal", "locator": LOCATOR})).hexdigest()}
                    boot.dispatch("/submit", body)
                    boot.worker.join()
                    v = boot.dispatch("/status", body)
                    self.assertEqual((v["state"], v.get("why")), ("DONE", None))
                    o = boot.owner
                    c = http.client.HTTPConnection("127.0.0.1", 27001, timeout=5)
                    c.request("GET", "/health")
                    self.assertEqual(c.getresponse().status, 200)
                    c.close()
                    self.assertEqual((o.phase, o.journal.recovered, boot.dispatch("/status", {"member": "legal", "boot": "discover"})["boot"]), ("CLOSED", False, o.boot))
                    o.child = subprocess.Popen(["sleep", "900"], start_new_session=True)
                    self.addCleanup(o.child.wait)
                    self.addCleanup(o.child.kill)
                    o.phase = "VERIFIED_CLOSED"
                    seen.append(o)
                self.assertEqual([x.child.poll() for x in seen], [-9, -9, None])
                boot.end()
        except OSError as exc:
            if exc.errno == 98:
                self.skipTest("another program has the ports of a service here")
            raise


for name in [n for n in dir(whole.TheRecovery) if n.startswith("test_")]:  # they have run in their own module
    setattr(Volumes, name, None)
